import requests
import re
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
import time
from typing import List, Dict, Optional, Set
import json
import dns.resolver
import smtplib
import base64
import os
from mistralai import Mistral
from together import Together
from dotenv import load_dotenv

load_dotenv()


class EmailCleaner:
    """Class to clean and fix extracted email addresses"""
    
    def __init__(self):
        self.email_pattern = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b')
        # Common email prefixes that might be valid
        self.common_prefixes = {
            'contact', 'info', 'careers', 'jobs', 'hr', 'recruiting', 'talent',
            'hiring', 'support', 'hello', 'admin', 'team', 'office', 'general',
            'sales', 'business', 'work', 'apply', 'recruitment', 'people',
            'media', 'press', 'investor', 'ir', 'relations', 'communications',
            'wecare', 'help', 'service', 'customer', 'contactus'
        }
    
    def clean_and_fix_emails(self, raw_emails: List[str], company_domain: str) -> List[str]:
        """Clean extracted emails and fix domain issues"""
        cleaned_emails = set()
        
        for email in raw_emails:
            # First, try to extract valid emails as-is
            valid_emails = self.email_pattern.findall(email.lower())
            
            for valid_email in valid_emails:
                # Check if domain looks corrupted (too long, multiple domains, etc.)
                email_parts = valid_email.split('@')
                if len(email_parts) == 2:
                    username, domain = email_parts
                    
                    # Fix corrupted domains
                    fixed_email = self._fix_domain_issues(username, domain, company_domain)
                    if fixed_email:
                        cleaned_emails.add(fixed_email)
            
            # Also try to extract potential email prefixes from corrupted text
            potential_emails = self._extract_from_corrupted_text(email, company_domain)
            cleaned_emails.update(potential_emails)
        
        return list(cleaned_emails)
    
    def _fix_domain_issues(self, username: str, domain: str, company_domain: str) -> Optional[str]:
        """Fix various domain corruption issues"""
        
        # Remove common suffixes that got appended
        domain_suffixes_to_remove = [
            'investor', 'careers', 'jobs', 'contact', 'get', 'productscompliance',
            'professionals', 'indiacontact', 'media', 'press', 'com', 'org', 'net'
        ]
        
        original_domain = domain
        
        # Check if domain contains the company domain
        if company_domain and company_domain in domain:
            # Extract just the company domain part
            if domain.startswith(company_domain):
                domain = company_domain
            else:
                # Find where company domain starts
                domain_start = domain.find(company_domain)
                if domain_start >= 0:
                    domain = company_domain
        
        # Remove suffixes that look like corrupted text
        for suffix in domain_suffixes_to_remove:
            if domain.endswith(suffix) and domain != suffix:
                # Remove the suffix but keep a valid domain
                if company_domain:
                    domain = company_domain
                else:
                    # Try to find a valid domain in the corrupted text
                    domain_parts = domain.split('.')
                    if len(domain_parts) >= 2:
                        # Keep first two parts if they look like a domain
                        potential_domain = '.'.join(domain_parts[:2])
                        if self._is_valid_domain_format(potential_domain):
                            domain = potential_domain
        
        # Validate the final domain
        if self._is_valid_domain_format(domain) and len(domain.split('.')) >= 2:
            return f"{username}@{domain}"
        
        # If domain is still corrupted, use company domain
        if company_domain and self._is_reasonable_username(username):
            return f"{username}@{company_domain}"
        
        return None
    
    def _extract_from_corrupted_text(self, corrupted_text: str, company_domain: str) -> Set[str]:
        """Extract potential email addresses from corrupted text"""
        potential_emails = set()
        
        if not company_domain:
            return potential_emails
        
        # Look for common email prefixes in the corrupted text
        text_lower = corrupted_text.lower()
        
        for prefix in self.common_prefixes:
            if prefix in text_lower:
                # Create potential email
                potential_email = f"{prefix}@{company_domain}"
                potential_emails.add(potential_email)
        
        # Also try to extract any word that looks like it could be an email prefix
        words = re.findall(r'\b[a-zA-Z][a-zA-Z0-9._-]*\b', corrupted_text)
        for word in words:
            word = word.lower()
            if (3 <= len(word) <= 20 and  # Reasonable length
                word.isalnum() or '_' in word or '.' in word or '-' in word):  # Valid characters
                
                # Skip if it's obviously not an email prefix
                skip_words = {'the', 'and', 'for', 'with', 'are', 'you', 'can', 'will', 'get', 'has'}
                if word not in skip_words:
                    potential_email = f"{word}@{company_domain}"
                    potential_emails.add(potential_email)
        
        return potential_emails
    
    def _is_valid_domain_format(self, domain: str) -> bool:
        """Check if domain has valid format"""
        if not domain or len(domain) < 4:  # Minimum: a.co
            return False
        
        # Basic domain validation
        domain_pattern = re.compile(r'^[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]\.[a-zA-Z]{2,}$')
        return bool(domain_pattern.match(domain))
    
    def _is_reasonable_username(self, username: str) -> bool:
        """Check if username is reasonable for an email"""
        if not username or len(username) < 2 or len(username) > 30:
            return False
        
        # Should contain mostly alphanumeric characters
        valid_chars = sum(1 for c in username if c.isalnum() or c in '._-')
        return valid_chars / len(username) > 0.7


class JobDataExtractor:
    """Main class to handle job data extraction and email discovery"""
    
    def __init__(self, api_token: str):
        self.api_token = api_token
        self.email_extractor = EmailExtractor()
        self.web_scraper = WebScraper()
    
    def fetch_job_data(self, search_params: Dict) -> Dict:
        """Fetch job data from theirstack API"""
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_token}"
        }
        
        response = requests.post(
            "https://api.theirstack.com/v1/jobs/search",
            headers=headers,
            json=search_params
        )
        
        if response.status_code == 200:
            print(len(response.json()))
            return response.json()
        else:
            raise Exception(f"API request failed: {response.status_code} - {response.text}")
    
    def process_job_data(self, job_data: Dict) -> List[Dict]:
        """Process job data and extract all available contact information"""
        results = []
        
        for job in job_data.get('data', []):
            job_info = {
                'job_title': job.get('job_title'),
                'company': job.get('company'),
                'company_domain': job.get('company_domain'),
                'company_url': job.get('company_object', {}).get('url'),
                'location': job.get('location'),
                'description': job.get('description', ''),
                'hiring_team_contacts': [],
                'emails': []
            }
            
            # Extract hiring team information (separate from emails)
            job_info['hiring_team_contacts'] = self.email_extractor.extract_from_hiring_team(
                job.get('hiring_team', [])
            )
            
            # Extract emails from job description with cleaning
            description_emails = self.email_extractor.extract_from_description(
                job.get('description', ''), job.get('company_domain')
            )
            job_info['emails'].extend(description_emails)
            
            # Scrape company website for additional emails
            if job_info['company_url']:
                scraped_emails = self.web_scraper.scrape_company_emails_with_cleaning(
                    job_info['company_url'], job_info['company_domain']
                )
                job_info['emails'].extend(scraped_emails)
            
            # Remove duplicates from emails
            job_info['emails'] = list(set(job_info['emails']))
            results.append(job_info)
        
        return results


class EmailExtractor:
    """Class to handle email extraction from various sources"""
    
    def __init__(self):
        # Improved email regex pattern
        self.email_pattern = re.compile(
            r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        )
        self.email_cleaner = EmailCleaner()
    
    def extract_from_hiring_team(self, hiring_team: List[Dict]) -> List[Dict]:
        """Extract contact information from hiring team data"""
        contacts = []
        
        for member in hiring_team:
            contact = {
                'name': member.get('full_name'),
                'first_name': member.get('first_name'),
                'role': member.get('role'),
                'linkedin_url': member.get('linkedin_url'),
                'email': None  # Will be filled if found
            }
            
            # Try to construct email based on common patterns
            if contact['name'] and contact['first_name']:
                # This would be enhanced with actual email discovery
                # For now, we'll rely on description parsing
                pass
            
            contacts.append(contact)
        
        return contacts
    
    def extract_from_description(self, description: str, company_domain: str = None) -> List[str]:
        """Extract emails from job description text with cleaning"""
        # First extract raw emails
        raw_emails = self.email_pattern.findall(description)
        
        # Clean and fix the emails
        if company_domain:
            cleaned_emails = self.email_cleaner.clean_and_fix_emails(raw_emails, company_domain)
            return [email.lower() for email in cleaned_emails]
        else:
            return [email.lower() for email in raw_emails]
    
    def generate_email_patterns(self, first_name: str, last_name: str, domain: str) -> List[str]:
        """Generate common email patterns for a person"""
        first = first_name.lower()
        last = last_name.lower()
        
        patterns = [
            f"{first}@{domain}",
            f"{last}@{domain}",
            f"{first}.{last}@{domain}",
            f"{first}_{last}@{domain}",
            f"{first[0]}{last}@{domain}",
            f"{first}{last[0]}@{domain}",
            f"{first}{last}@{domain}"
        ]
        
        return patterns


class WebScraper:
    """Class to handle web scraping for email discovery"""
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        })
        self.email_pattern = re.compile(
            r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
        )
    
    def scrape_company_emails(self, company_url: str) -> List[str]:
        """Scrape company website for email addresses"""
        emails = set()
        
        try:
            # Scrape main page
            main_emails = self._scrape_page(company_url)
            emails.update(main_emails)
            
            # Try common pages that might have contact info
            common_pages = [
                '/contact', '/contact-us', '/about', '/team', 
                '/careers', '/jobs', '/staff', '/people'
            ]
            
            for page in common_pages:
                page_url = urljoin(company_url, page)
                try:
                    page_emails = self._scrape_page(page_url)
                    emails.update(page_emails)
                    time.sleep(1)  # Be respectful with requests
                except:
                    continue
            
        except Exception as e:
            print(f"Error scraping {company_url}: {e}")
        
        return list(emails)
    
    def _scrape_page(self, url: str) -> Set[str]:
        """Scrape a single page for email addresses"""
        emails = set()
        
        try:
            response = self.session.get(url, timeout=10)
            response.raise_for_status()
            
            # Parse with BeautifulSoup
            soup = BeautifulSoup(response.content, 'html.parser')
            
            # Remove script and style elements
            for script in soup(["script", "style"]):
                script.decompose()
            
            # Get text content
            text = soup.get_text()
            
            # Find emails in text
            found_emails = self.email_pattern.findall(text)
            emails.update([email.lower() for email in found_emails])
            
            # Also check href attributes for mailto links
            for link in soup.find_all('a', href=True):
                href = link['href']
                if href.startswith('mailto:'):
                    email = href.replace('mailto:', '').split('?')[0]
                    if self.email_pattern.match(email):
                        emails.add(email.lower())
        
        except Exception as e:
            print(f"Error scraping page {url}: {e}")
        
        return emails
    
    def scrape_company_emails_with_cleaning(self, company_url: str, company_domain: str) -> List[str]:
        """Scrape company website and clean found emails"""
        raw_emails = list(self.scrape_company_emails(company_url))
        
        # Use email cleaner to fix any issues
        if company_domain:
            email_cleaner = EmailCleaner()
            cleaned_emails = email_cleaner.clean_and_fix_emails(raw_emails, company_domain)
            return cleaned_emails
        
        return raw_emails


class EmailValidator:
    """Class to validate and verify email addresses"""
    
    @staticmethod
    def is_valid_email(email: str) -> bool:
        """Basic email validation"""
        pattern = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b')
        return bool(pattern.match(email))
    
    @staticmethod
    def filter_business_emails(emails: List[str]) -> List[str]:
        """Filter out common non-business email domains"""
        excluded_domains = {
            'gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com',
            'aol.com', 'icloud.com', 'protonmail.com'
        }
        
        business_emails = []
        for email in emails:
            domain = email.split('@')[1] if '@' in email else ''
            if domain.lower() not in excluded_domains:
                business_emails.append(email)
        
        return business_emails
    
    @staticmethod
    def verify_email_smtp(email: str) -> bool:
        """Verify email deliverability using SMTP"""
        domain = email.split('@')[1]
        try:
            # Get MX record
            records = dns.resolver.resolve(domain, 'MX')
            mx_record = str(records[0].exchange)
            # Connect to mail server
            server = smtplib.SMTP(timeout=10)
            server.connect(mx_record)
            server.helo()
            server.mail('test@example.com')
            code, _ = server.rcpt(email)
            server.quit()
            return code == 250
        except Exception as e:
            print(f"SMTP verification failed for {email}: {e}")
            return False
    
    @staticmethod
    def verify_emails_batch(emails: List[str], max_concurrent: int = 5) -> List[Dict[str, any]]:
        """Verify multiple emails with results and timing info"""
        verified_emails = []
        
        for i, email in enumerate(emails):
            print(f"Verifying email {i+1}/{len(emails)}: {email}")
            start_time = time.time()
            
            result = {
                'email': email,
                'is_valid_format': EmailValidator.is_valid_email(email),
                'is_deliverable': False,
                'verification_time': 0,
                'error': None
            }
            
            if result['is_valid_format']:
                try:
                    result['is_deliverable'] = EmailValidator.verify_email_smtp(email)
                except Exception as e:
                    result['error'] = str(e)
            
            result['verification_time'] = round(time.time() - start_time, 2)
            verified_emails.append(result)
            
            # Add delay between verifications to be respectful
            if i < len(emails) - 1:
                time.sleep(2)
        
        return verified_emails


class ResumeParser:
    """Class to handle resume parsing using Mistral OCR"""
    
    def __init__(self, mistral_api_key: str):
        self.client = Mistral(api_key=mistral_api_key)
    
    def encode_pdf(self, pdf_path: str) -> Optional[str]:
        """Encode the pdf to base64."""
        try:
            with open(pdf_path, "rb") as pdf_file:
                return base64.b64encode(pdf_file.read()).decode('utf-8')
        except FileNotFoundError:
            print(f"Error: The file {pdf_path} was not found.")
            return None
        except Exception as e:
            print(f"Error encoding PDF: {e}")
            return None
    
    def parse_resume(self, pdf_path: str) -> Optional[str]:
        """Parse resume from PDF using Mistral OCR"""
        base64_pdf = self.encode_pdf(pdf_path)
        if not base64_pdf:
            return None
        
        try:
            ocr_response = self.client.ocr.process(
                model="mistral-ocr-latest",
                document={
                    "type": "document_url",
                    "document_url": f"data:application/pdf;base64,{base64_pdf}" 
                },
                include_image_base64=True
            )
            return ocr_response.text if hasattr(ocr_response, 'text') else str(ocr_response)
        except Exception as e:
            print(f"Error parsing resume: {e}")
            return None


class EmailGenerator:
    """Class to generate personalized emails using Together AI"""
    
    def __init__(self, together_api_key: Optional[str] = None):
        self.client = Together()
    
    def extract_personal_details(self, resume_text: str, job_info: Dict) -> Dict:
        """Extract personal details for email personalization"""
        prompt = f"""
        Analyze the following resume and job information to extract key personal details for email personalization:

        RESUME:
        {resume_text[:3000]}  # Limit to avoid token limits

        JOB INFORMATION:
        - Company: {job_info.get('company', 'N/A')}
        - Job Title: {job_info.get('job_title', 'N/A')}
        - Location: {job_info.get('location', 'N/A')}
        - Company Domain: {job_info.get('company_domain', 'N/A')}

        Extract and return ONLY a JSON object with these fields:
        {{
            "candidate_name": "Full name from resume",
            "current_role": "Current job title/role",
            "years_experience": "Number of years of experience",
            "key_skills": ["skill1", "skill2", "skill3"],
            "relevant_experience": "Most relevant experience for this job",
            "education": "Highest education degree",
            "notable_companies": ["company1", "company2"],
            "certifications": ["cert1", "cert2"],
            "personal_connection": "Any connection to the company/location/industry"
        }}
        """
        
        try:
            response = self.client.chat.completions.create(
                model="meta-llama/Llama-3.3-70B-Instruct-Turbo-Free",
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3
            )
            
            # Extract JSON from response
            content = response.choices[0].message.content
            json_start = content.find('{')
            json_end = content.rfind('}') + 1
            
            if json_start >= 0 and json_end > json_start:
                json_str = content[json_start:json_end]
                return json.loads(json_str)
            else:
                return {}
                
        except Exception as e:
            print(f"Error extracting personal details: {e}")
            return {}
    
    def generate_personalized_email(self, resume_text: str, job_info: Dict, recruiter_info: Dict = None) -> str:
        """Generate a personalized email based on resume and job description"""
        
        # Extract personal details first
        personal_details = self.extract_personal_details(resume_text, job_info)
        
        # Get recruiter name if available
        recruiter_name = "Hiring Manager"
        if recruiter_info and recruiter_info.get('name'):
            recruiter_name = recruiter_info['name'].split()[0]  # First name only
        elif job_info.get('hiring_team_contacts'):
            first_contact = job_info['hiring_team_contacts'][0]
            if first_contact.get('first_name'):
                recruiter_name = first_contact['first_name']
        
        # Create comprehensive prompt for email generation
        email_prompt = f"""
        Create a personalized, professional email for a job application with these requirements:

        CANDIDATE DETAILS:
        {json.dumps(personal_details, indent=2)}

        JOB DETAILS:
        - Company: {job_info.get('company')}
        - Position: {job_info.get('job_title')}
        - Location: {job_info.get('location')}
        - Job Description: {job_info.get('description', '')[:2000]}

        RECRUITER: {recruiter_name}

        EMAIL REQUIREMENTS:
        1. Professional yet personable tone
        2. Subject line that stands out
        3. Personal connection/hook in opening
        4. Highlight 2-3 most relevant experiences/skills
        5. Show knowledge about the company/role
        6. Clear call-to-action
        7. Professional closing
        8. Keep under 200 words
        9. Use personal details naturally, don't force them
        10. Make it feel authentic, not templated

        PERSONAL TOUCH IDEAS:
        - Reference specific technologies/skills from job description
        - Mention company mission/values if known
        - Reference location connection if applicable
        - Highlight unique relevant experience
        - Show enthusiasm for specific aspects of the role

        Format as:
        Subject: [Subject Line]

        [Email Body]

        Generate the complete email now:
        """
        
        try:
            response = self.client.chat.completions.create(
                model="meta-llama/Llama-3.3-70B-Instruct-Turbo-Free",
                messages=[{"role": "user", "content": email_prompt}],
                temperature=0.7  # Higher creativity for personalization
            )
            
            return response.choices[0].message.content
            
        except Exception as e:
            print(f"Error generating email: {e}")
            return self._generate_fallback_email(personal_details, job_info, recruiter_name)
    
    def _generate_fallback_email(self, personal_details: Dict, job_info: Dict, recruiter_name: str) -> str:
        """Generate a basic fallback email if AI generation fails"""
        candidate_name = personal_details.get('candidate_name', 'Your Name')
        company = job_info.get('company', 'Company')
        position = job_info.get('job_title', 'Position')
        
        return f"""Subject: Application for {position} - {candidate_name}

Dear {recruiter_name},

I hope this email finds you well. I'm writing to express my strong interest in the {position} role at {company}.

With my background in software engineering and relevant experience, I believe I would be a valuable addition to your team. I'm particularly excited about the opportunity to contribute to {company}'s mission and work with cutting-edge technologies.

I'd love to discuss how my skills align with your needs. Would you be available for a brief conversation this week?

Thank you for your time and consideration.

Best regards,
{candidate_name}"""


class JobEmailWorkflow:
    """Main workflow class that orchestrates the entire process"""
    
    def __init__(self, theirstack_token: str, mistral_api_key: str, together_api_key: Optional[str] = None):
        self.job_extractor = JobDataExtractor(theirstack_token)
        self.resume_parser = ResumeParser(mistral_api_key)
        self.email_generator = EmailGenerator(together_api_key)
    
    def run_complete_workflow(self, search_params: Dict, resume_path: str, verify_emails: bool = True) -> List[Dict]:
        """Run the complete workflow from job search to email generation"""
        
        print("🔍 Fetching job data...")
        job_data = self.job_extractor.fetch_job_data(search_params)
        
        print("📧 Processing job data and extracting emails...")
        job_results = self.job_extractor.process_job_data(job_data)
        
        print("📄 Parsing resume...")
        resume_text = self.resume_parser.parse_resume(resume_path)
        if not resume_text:
            print("❌ Failed to parse resume. Cannot generate personalized emails.")
            return job_results
        
        print("✅ Resume parsed successfully!")
        
        # Process each job
        final_results = []
        for i, job_info in enumerate(job_results, 1):
            print(f"\n--- Processing Job {i}: {job_info['job_title']} at {job_info['company']} ---")
            
            # Get business emails
            business_emails = EmailValidator.filter_business_emails(job_info['emails'])
            
            if business_emails and verify_emails:
                print("🔍 Verifying emails...")
                verified_results = EmailValidator.verify_emails_batch(business_emails)
                valid_emails = [r['email'] for r in verified_results if r['is_deliverable']]
            else:
                valid_emails = business_emails
            
            job_result = {
                **job_info,
                'valid_emails': valid_emails,
                'personalized_emails': []
            }
            
            if valid_emails:
                print(f"✅ Found {len(valid_emails)} valid email(s)")
                print("🤖 Generating personalized email...")
                
                # Generate personalized email
                recruiter_info = job_info['hiring_team_contacts'][0] if job_info['hiring_team_contacts'] else None
                personalized_email = self.email_generator.generate_personalized_email(
                    resume_text, job_info, recruiter_info
                )
                
                job_result['personalized_emails'] = [{
                    'recipients': valid_emails,
                    'email_content': personalized_email
                }]
                
                print("📧 Email generated successfully!")
                print(f"\n{'-'*50}")
                print("GENERATED EMAIL:")
                print(f"{'-'*50}")
                print(personalized_email)
                print(f"{'-'*50}\n")
            else:
                print("❌ No valid emails found for this job")
            
            final_results.append(job_result)
        
        return final_results


def main():
    """Main function to demonstrate the complete workflow"""
    
    # API tokens (replace with your actual tokens)
    THEIRSTACK_TOKEN = os.environ.get("THEIRSTACK_TOKEN")
    MISTRAL_API_KEY = os.environ.get("MISTRAL_API_KEY")
    TOGETHER_API_KEY = os.environ.get("TOGETHER_API_KEY")
    
    # Resume path (update this to your actual resume path)
    RESUME_PATH = "Vihit Khetle Resume SWE Degree Updated.pdf"
    
    # Search parameters
    search_params = {
        "page": 0,
        "limit": 2,  # Reduced for testing
        "job_title_or": ["Python Developer"],
        "posted_at_max_age_days": 30,
        "company_country_code_or": ["US"],
        "hiring_managers_exists": True
    }
    
    try:
        # Initialize the complete workflow
        workflow = JobEmailWorkflow(
            theirstack_token=THEIRSTACK_TOKEN,
            mistral_api_key=MISTRAL_API_KEY,
            together_api_key=TOGETHER_API_KEY
        )
        
        # Run the complete workflow
        results = workflow.run_complete_workflow(
            search_params=search_params,
            resume_path=RESUME_PATH,
            verify_emails=True  # Set to False to skip SMTP verification for faster testing
        )
        
        # Summary
        print(f"\n{'='*60}")
        print("WORKFLOW SUMMARY")
        print(f"{'='*60}")
        
        total_jobs = len(results)
        jobs_with_emails = len([r for r in results if r['valid_emails']])
        total_emails = sum(len(r['valid_emails']) for r in results)
        
        print(f"📊 Total jobs processed: {total_jobs}")
        print(f"📧 Jobs with valid emails: {jobs_with_emails}")
        print(f"✅ Total verified emails: {total_emails}")
        print(f"🤖 Personalized emails generated: {len([r for r in results if r['personalized_emails']])}")
        
        # Save results to file
        with open('job_email_results.json', 'w') as f:
            json.dump(results, f, indent=2, default=str)
        print(f"\n💾 Results saved to 'job_email_results.json'")
        
    except Exception as e:
        print(f"❌ Workflow failed: {e}")



if __name__ == "__main__":
    # Run the complete workflow
    main()
    