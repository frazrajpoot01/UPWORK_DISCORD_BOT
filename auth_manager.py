import os
import time
import logging
import json
from datetime import datetime
from seleniumbase import Driver

# Import the new logging function
from history_logger import log_token_event

logger = logging.getLogger(__name__)

class AuthManager:
    def __init__(self):
        # Persistent profile directory to store session/cookies
        self.profile_dir = os.path.join(os.getcwd(), "chrome_profile")
        if not os.path.exists(self.profile_dir):
            os.makedirs(self.profile_dir)

    def get_fresh_credentials(self) -> dict:
        logger.info("Launching Stealth Headless Browser...")
        log_token_event("BROWSER_START", "Launching Stealth Headless Browser to fetch new tokens.")
        
        # Use headless2=True for the modern 'New Headless' mode
        # uc=True enables Undetected Mode (anti-bot bypass)
        driver = Driver(
            uc=True,
            headless2=True, 
            user_data_dir=self.profile_dir,
            no_sandbox=True,
            disable_gpu=True,
        )
        
        try:
            # Mask the automation flag in the browser's JavaScript
            driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": """
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    })
                """
            })

            # Target a job search page to trigger cookie generation
            url = "https://www.upwork.com/nx/search/jobs/?q=python&sort=recency"
            driver.get(url)
            
            logger.info("Waiting 15s for Cloudflare and page content...")
            time.sleep(15)

            # Check for Access Denied
            if "Access Denied" in driver.page_source:
                logger.error("Bypass failed. Try running once with headless2=False.")
                log_token_event("BYPASS_FAILED", "Cloudflare blocked the headless browser.")
                return None

            # 1. Extract Cookies
            raw_cookies = driver.get_cookies()
            formatted_cookies = {cookie['name']: cookie['value'] for cookie in raw_cookies}
            
            # 2. Extract User-Agent (Cloudscraper MUST use the same UA as the browser)
            user_agent = driver.execute_script("return navigator.userAgent;")
            
            # 3. Extract Local Storage (Needed for the OAuth token)
            local_storage = driver.execute_script("""
                return {
                    'oauth_token': localStorage.getItem('oauth2_global_js_token'),
                    'visitor_id': localStorage.getItem('visitorId')
                }
            """)

            logger.info(f"Successfully extracted {len(formatted_cookies)} cookies.")
            
            credentials = {
                "cookies": formatted_cookies,
                "local_storage": local_storage,
                "user_agent": user_agent,
                "timestamp": datetime.now().isoformat() # Save the exact creation time
            }

            # Automatically save to tokens.json
            try:
                with open("tokens.json", "w", encoding="utf-8") as f:
                    json.dump(credentials, f, indent=4)
                logger.info("Successfully saved credentials to tokens.json")
                log_token_event("TOKENS_SAVED", f"Fresh tokens generated and saved. ({len(formatted_cookies)} cookies)")
            except Exception as file_err:
                logger.error(f"Failed to save tokens.json: {file_err}")
                log_token_event("FILE_ERROR", f"Failed to save tokens.json: {file_err}")

            return credentials

        except Exception as e:
            logger.error(f"AuthManager error: {e}")
            log_token_event("AUTH_ERROR", f"An unexpected error occurred: {e}")
            return None
            
        finally:
            try:
                driver.quit()
            except:
                pass

if __name__ == "__main__":
    # Test script to verify it works independently
    logging.basicConfig(level=logging.INFO)
    auth = AuthManager()
    creds = auth.get_fresh_credentials()
    if creds:
        print("\n--- TEST SUCCESSFUL ---")
        print(f"User-Agent: {creds['user_agent']}")
        print(f"Token Found: {bool(creds['local_storage']['oauth_token'])}")
        print(f"Cookies Count: {len(creds['cookies'])}")
        print("Check your directory to confirm tokens.json was created!")