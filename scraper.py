import os
import cloudscraper
import json
import logging
from datetime import datetime, timedelta
from auth_manager import AuthManager

# Import the new logging function
from history_logger import log_token_event

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class UpworkScraper:
    def __init__(self):
        self.session = cloudscraper.create_scraper(
            browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True}
        )
        self.auth_manager = AuthManager()
        
        self.token_timestamp = None
        self.token_lifetime = timedelta(hours=11) 
        
        self.headers = {
            'accept': 'application/json, text/plain, */*',
            'accept-language': 'en-US,en;q=0.9',
            'content-type': 'application/json',
            'origin': 'https://www.upwork.com',
            'referer': 'https://www.upwork.com/nx/search/jobs/',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-origin',
            'x-requested-with': 'XMLHttpRequest'
        }

    def load_saved_session(self):
        """Attempts to load and validate tokens from tokens.json."""
        if not os.path.exists("tokens.json"):
            return False
            
        try:
            with open("tokens.json", "r", encoding="utf-8") as f:
                creds = json.load(f)
                
            # Check if we have a timestamp and if it's still valid
            saved_time_str = creds.get("timestamp")
            if not saved_time_str:
                return False
                
            saved_time = datetime.fromisoformat(saved_time_str)
            elapsed = datetime.now() - saved_time
            
            if elapsed < self.token_lifetime:
                # Tokens are valid! Load them directly into RAM.
                self.session.cookies.update(creds['cookies'])
                self.headers['user-agent'] = creds.get('user_agent')
                token = creds['local_storage'].get('oauth_token') or creds['cookies'].get('UniversalSearchNuxt_vt')
                if token and token != "null":
                    self.headers['authorization'] = f'Bearer {str(token).replace("\"", "").strip()}'
                self.session.headers.update(self.headers)
                
                # Sync the stopwatch to the saved time
                self.token_timestamp = saved_time
                logger.info("✅ Loaded VALID tokens from tokens.json. Skipping browser launch.")
                
                # LOG EVENT
                log_token_event("LOAD_SAVED", "Loaded valid tokens from memory. Skipping browser.")
                return True
            else:
                logger.info("⚠️ Saved tokens are older than 11 hours. Need fresh ones.")
                
                # LOG EVENT
                log_token_event("TOKENS_EXPIRED", "Saved tokens passed 11-hour mark. Refresh required.")
                return False
                
        except Exception as e:
            logger.error(f"Error reading tokens.json: {e}")
            return False
            
    def should_refresh(self):
        """Check if 11 hours have passed since the last refresh."""
        if not self.token_timestamp:
            return True
        elapsed = datetime.now() - self.token_timestamp
        return elapsed >= self.token_lifetime

    def refresh_session(self, force_browser=False):
        """Loads saved session or launches browser if needed."""
        
        # 1. First, try to load from the file (unless we are forced to use the browser)
        if not force_browser and self.load_saved_session():
            return True
            
        # 2. If the file fails, is expired, or we forced it, launch the AuthManager
        logger.info("Launching browser to get fresh credentials...")
        creds = self.auth_manager.get_fresh_credentials()
        
        if creds and creds.get('cookies'):
            self.session.cookies.clear()
            self.session.cookies.update(creds['cookies'])
            self.headers['user-agent'] = creds.get('user_agent')
            token = creds['local_storage'].get('oauth_token') or creds['cookies'].get('UniversalSearchNuxt_vt')
            if token and token != "null":
                self.headers['authorization'] = f'Bearer {str(token).replace("\"", "").strip()}'
            self.session.headers.update(self.headers)
            
            # Update the timestamp after a successful refresh
            self.token_timestamp = datetime.now()
            logger.info("✅ Session updated successfully from browser.")
            return True
            
        return False

    def fetch_jobs(self, search_query: str) -> dict:
        # Proactively check the timer before making the request
        if self.should_refresh():
            log_token_event("PROACTIVE_REFRESH", "11-hour timer hit before fetching jobs. Triggering forced refresh.")
            
            # FIXED: explicitly force the browser and safely abort if the browser gets blocked
            if not self.refresh_session(force_browser=True):
                return None 

        graphql_payload = {
            'query': '''
              query visitorJobSearch($requestVariables: VisitorJobSearchV1Request!) {
                search {
                  universalSearchNuxt {
                    visitorJobSearchV1(request: $requestVariables) {
                      results {
                        id
                        title
                        description
                        jobTile {
                          job {
                            id
                            ciphertext: cipherText
                            jobType
                            hourlyBudgetMax
                            hourlyBudgetMin
                            contractorTier
                            publishTime
                            fixedPriceAmount { amount }
                          }
                        }
                      }
                    }
                  }
                }
              }
            ''',
            'variables': {'requestVariables': {'userQuery': search_query, 'sort': 'recency', 'paging': {'offset': 0, 'count': 10}}}
        }
        try:
            url = "https://www.upwork.com/api/graphql/v1?alias=visitorJobSearch"
            response = self.session.post(url, json=graphql_payload, timeout=15)
            
            # Reactive check: FORCE the browser launch if we hit a 401/403
            if response.status_code in [401, 403]:
                log_token_event("REACTIVE_REFRESH", f"Upwork threw a {response.status_code} error on search. Forced a browser refresh.")
                
                # FIXED: Ensure we abort the attempt if the reactive refresh fails
                if self.refresh_session(force_browser=True):
                    response = self.session.post(url, json=graphql_payload, timeout=15)
                else:
                    return None
                    
            return response.json()
        except Exception as e:
            logger.error(f"Search error: {e}")
            return None

    def fetch_job_details(self, ciphertext: str) -> dict:
        if self.should_refresh():
            log_token_event("PROACTIVE_REFRESH", "11-hour timer hit before fetching details. Triggering forced refresh.")
            
            # FIXED: explicitly force the browser and safely abort if the browser gets blocked
            if not self.refresh_session(force_browser=True):
                return None
            
        graphql_payload = {
            'query': '''
              query visitorJobDetails($ciphertext: String!) {
                job(ciphertext: $ciphertext) {
                  description
                  proposalsTier
                  client {
                    location { country }
                    paymentVerificationStatus
                    totalSpent { amount }
                  }
                }
              }
            ''',
            'variables': {'ciphertext': ciphertext}
        }
        try:
            url = "https://www.upwork.com/api/graphql/v1?alias=visitorJobDetails"
            headers = self.headers.copy()
            headers['referer'] = f"https://www.upwork.com/jobs/{ciphertext}"
            response = self.session.post(url, json=graphql_payload, headers=headers, timeout=15)
            
            # Reactive check for details as well
            if response.status_code in [401, 403]:
                log_token_event("REACTIVE_REFRESH", f"Upwork threw a {response.status_code} error on details fetch. Forced a browser refresh.")
                
                # FIXED: Ensure we abort the attempt if the reactive refresh fails
                if self.refresh_session(force_browser=True):
                    response = self.session.post(url, json=graphql_payload, headers=headers, timeout=15)
                else:
                    return None
                
            return response.json()
        except Exception as e:
            logger.error(f"Details error: {e}")
            return None