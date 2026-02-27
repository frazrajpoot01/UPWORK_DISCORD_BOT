import cloudscraper
import json
import logging
from datetime import datetime, timedelta
from auth_manager import AuthManager

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class UpworkScraper:
    def __init__(self):
        self.session = cloudscraper.create_scraper(
            browser={'browser': 'chrome', 'platform': 'windows', 'desktop': True}
        )
        self.auth_manager = AuthManager()
        
        # --- NEW: Phase 3 Proactive Refresh Tracking ---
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
        
    def should_refresh(self):
        """Check if 11 hours have passed since the last refresh."""
        if not self.token_timestamp:
            return True
        elapsed = datetime.now() - self.token_timestamp
        return elapsed >= self.token_lifetime

    def refresh_session(self):
        creds = self.auth_manager.get_fresh_credentials()
        if creds and creds.get('cookies'):
            self.session.cookies.clear()
            self.session.cookies.update(creds['cookies'])
            self.headers['user-agent'] = creds.get('user_agent')
            token = creds['local_storage'].get('oauth_token') or creds['cookies'].get('UniversalSearchNuxt_vt')
            if token and token != "null":
                self.headers['authorization'] = f'Bearer {str(token).replace("\"", "").strip()}'
            self.session.headers.update(self.headers)
            
            # --- NEW: Update the timestamp after a successful refresh ---
            self.token_timestamp = datetime.now()
            logger.info("Session updated successfully.")
            return True
        return False

    def fetch_jobs(self, search_query: str) -> dict:
        # --- NEW: Proactively check the timer before making the request ---
        if self.should_refresh():
            logger.info("Token lifetime reached (11 hours). Proactively refreshing...")
            self.refresh_session()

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
            
            # Keep the reactive check as a fallback fail-safe
            if response.status_code in [401, 403] and self.refresh_session():
                response = self.session.post(url, json=graphql_payload, timeout=15)
            return response.json()
        except Exception as e:
            logger.error(f"Search error: {e}")
            return None

    def fetch_job_details(self, ciphertext: str) -> dict:
        # Also proactively check here just in case a fetch_job_details call triggers right at the 11-hour mark
        if self.should_refresh():
            self.refresh_session()
            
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
            return response.json()
        except Exception as e:
            logger.error(f"Details error: {e}")
            return None