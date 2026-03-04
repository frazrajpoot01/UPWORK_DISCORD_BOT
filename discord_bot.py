import discord
from discord.ext import commands, tasks
import os
import logging
import asyncio
import json
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone
from dotenv import load_dotenv
from scraper import UpworkScraper
from database import DatabaseManager

load_dotenv()
logger = logging.getLogger(__name__)

class UpworkBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)
        
        self.scraper = UpworkScraper()
        self.db = DatabaseManager()
        
        # Load configuration file on startup
        self.load_config()

    def load_config(self):
        try:
            with open('config.json', 'r') as f:
                self.config = json.load(f)
            self.tracked_urls = self.config.get('tracked_urls', [])
            self.fetch_interval = self.config.get('fetch_interval', 10)
            logger.info(f"Loaded {len(self.tracked_urls)} tracked URLs from config.")
        except FileNotFoundError:
            logger.error("config.json not found! Autonomous scraping is paused until created.")
            self.tracked_urls = []
            self.fetch_interval = 10

    async def setup_hook(self):
        logger.info("Fraz Upwork Bot Starting...")
        # --- FIXED: Run the initial session refresh in a background thread ---
        await asyncio.to_thread(self.scraper.refresh_session)
        
        if self.tracked_urls:
            self.job_scraper_loop.change_interval(seconds=self.fetch_interval)
            self.job_scraper_loop.start()

    def get_time_ago(self, publish_time_str):
        if not publish_time_str: return "Just now"
        try:
            publish_time = datetime.fromisoformat(publish_time_str.replace("Z", "+00:00"))
            diff = datetime.now(timezone.utc) - publish_time
            minutes = int(diff.total_seconds() / 60)
            if minutes < 1: return "Less than a minute ago"
            if minutes < 60: return f"{minutes} minutes ago"
            hours = minutes // 60
            if hours < 24: return f"{hours} hours ago"
            return f"{hours // 24} days ago"
        except: return "Recent"

    def clean_text(self, text):
        if not text: return ""
        return text.replace('H^', '').replace('^H', '').strip()

    def extract_query_from_url(self, url):
        """Extracts the 'q' parameter from an Upwork search URL."""
        parsed_url = urlparse(url)
        query_params = parse_qs(parsed_url.query)
        return query_params.get('q', [''])[0]

    async def process_and_post_job(self, destination, job_wrapper, search_job, ciphertext, label, job_id, search_keyword, is_manual=False):
        """Formats data, filters by keyword, stores it in DB, and posts to Discord."""
        # --- FIXED: Fetch job details in a background thread ---
        details_response = await asyncio.to_thread(self.scraper.fetch_job_details, ciphertext)
        
        title = self.clean_text(job_wrapper.get('title'))
        posted = self.get_time_ago(search_job.get('publishTime'))
        
        job_type = search_job.get('jobType')
        if job_type == 'HOURLY':
            budget = f"${search_job.get('hourlyBudgetMin')}-${search_job.get('hourlyBudgetMax')}/hr"
        else:
            fixed = search_job.get('fixedPriceAmount', {})
            budget = f"${fixed.get('amount')} (Fixed)" if fixed else "Fixed"
        
        level_map = {"EntryLevel": "Entry", "IntermediateLevel": "Intermediate", "ExpertLevel": "Expert"}
        level = level_map.get(search_job.get('contractorTier'), "Not Specified")
        
        detection_time = datetime.now().strftime("%H:%M")
        
        description = self.clean_text(job_wrapper.get('description'))
        proposals = "0 to 5" 
        client_info = "Unverified, Unknown, $0 spent"
        
        if details_response and 'data' in details_response:
            job_detail = details_response['data'].get('job', {})
            if job_detail:
                description = self.clean_text(job_detail.get('description') or description)
                proposals = job_detail.get('proposalsTier', "0 to 5")
                client = job_detail.get('client', {})
                if client:
                    loc = client.get('location', {}).get('country', 'Unknown')
                    spent = client.get('totalSpent', {}).get('amount', 0)
                    v_status = "Verified" if client.get('paymentVerificationStatus') == "VERIFIED" else "Unverified"
                    client_info = f"{v_status}, {loc}, ${spent} spent"

        # ---------------------------------------------------------
        # NEW CHECK: Ensure keyword is in Title OR Description
        # ---------------------------------------------------------
        keyword_lower = search_keyword.lower()
        if keyword_lower not in title.lower() and keyword_lower not in description.lower():
            return # Abort processing so it doesn't post to Discord or save to DB
        # ---------------------------------------------------------

        # 1. SAVE TO THE DATABASE FIRST IN SEPARATE COLUMNS
        self.db.mark_job_as_seen(job_id, label, title, posted, budget, level, detection_time, proposals, description, ciphertext)
        
        # 2. FETCH FROM THE DATABASE
        saved_job = self.db.get_job(job_id, label)
        if not saved_job:
            return
            
        f_title, f_posted, f_budget, f_level, f_time, f_proposals, f_desc, f_ciphertext = saved_job

        # 3. FORMAT EXACTLY AS REQUESTED FOR DISCORD OUTPUT
        fetched_text = (
            f"Title: {f_title}\n"
            f"Posted: {f_posted}\n"
            f"Budget/Rate: {f_budget}\n"
            f"Level: {f_level}\n"
            f"Time: {f_time}\n"
            f"Proposals: {f_proposals}\n"
            f"{f_desc}"
        )

        # 4. POST TO DISCORD USING THE DB DATA
        header = f"🎯 **MANUAL SEARCH: {label}**" if is_manual else f"🚀 **NEW JOB: {label}**"
        
        preview_text = fetched_text[:300] + "..." if len(fetched_text) > 300 else fetched_text
        
        output = (
            f"\n{header}\n"
            f"```text\n{preview_text}\n```\n"
            f"[Apply Here](https://www.upwork.com/jobs/{f_ciphertext})"
        )
        
        try:
            msg = await destination.send(output)
            thread = await msg.create_thread(name=f"Details: {f_title[:40]}")
            full_desc = fetched_text[:1900] + ("..." if len(fetched_text) > 1900 else "")
            await thread.send(f"**Full Database Record:**\n```text\n{full_desc}\n```")
        except Exception as e:
            logger.error(f"Post error: {e}")

    async def execute_manual_search(self, ctx, keyword: str):
        """Handles on-the-fly manual searches triggered by users."""
        await ctx.send(f"🔍 Searching Upwork for `{keyword}`...")
        # --- FIXED: Run manual search in a background thread ---
        response = await asyncio.to_thread(self.scraper.fetch_jobs, keyword)
        
        if not response or 'data' not in response:
            await ctx.send("❌ Could not fetch jobs right now.")
            return

        try:
            results = response['data']['search']['universalSearchNuxt']['visitorJobSearchV1']['results']
        except KeyError:
            await ctx.send("❌ Error parsing the Upwork response.")
            return

        if not results:
            await ctx.send(f"❌ No recent jobs found for `{keyword}`.")
            return

        await ctx.send(f"📊 Analyzing **{len(results)}** jobs for exact match with `{keyword}`...")
        
        count = 0
        for job_wrapper in results:
            job_id = job_wrapper.get('id')
            search_job = job_wrapper.get('jobTile', {}).get('job', {})
            ciphertext = search_job.get('ciphertext')
            
            if not ciphertext: continue
            
            # Post directly to the channel where the user typed the command
            # Note: Passed 'keyword' directly to search_keyword parameter
            await self.process_and_post_job(ctx.channel, job_wrapper, search_job, ciphertext, keyword, job_id, search_keyword=keyword, is_manual=True)
            count += 1
            
        await ctx.send(f"✅ Finished processing {count} jobs for `{keyword}`.")

    @tasks.loop(seconds=10)
    async def job_scraper_loop(self):
        """Autonomous loop running in the background for config URLs."""
        for url_config in self.tracked_urls:
            target_channel_id = url_config.get('channel_id')
            channel = self.get_channel(target_channel_id)
            
            if not channel:
                logger.error(f"Could not find Discord channel with ID {target_channel_id}")
                continue

            #---------------------------Save the parsed word from url in search_query
            search_query = self.extract_query_from_url(url_config.get('url', ''))
            label = url_config.get('label', 'Unknown Label')

            if not search_query:
                continue

            # ----------------------------Send it to scrapper--  Run autonomous fetch in a background thread ---
            response = await asyncio.to_thread(self.scraper.fetch_jobs, search_query)
            
            if not response or 'data' not in response: 
                continue

            try:
                results = response['data']['search']['universalSearchNuxt']['visitorJobSearchV1']['results']
            except KeyError: 
                continue

            #--------------------------Recieve jobs from upwork in results
            for job_wrapper in results:
                job_id = job_wrapper.get('id')
                
                # Deduplication check
                if not self.db.is_new_job(job_id, label): continue
                
                search_job = job_wrapper.get('jobTile', {}).get('job', {})
                ciphertext = search_job.get('ciphertext')
                if not ciphertext: continue

                #-----------------send the job to final pipeline
                # Note: Passed search_query directly to search_keyword parameter
                await self.process_and_post_job(channel, job_wrapper, search_job, ciphertext, label, job_id, search_keyword=search_query, is_manual=False)
                
            await asyncio.sleep(2) # Pause between URL checks to be safe

    @job_scraper_loop.before_loop
    async def before_scraper_loop(self):
        await self.wait_until_ready()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    bot = UpworkBot()
    
    @bot.command(name="search")
    async def search(ctx, *, keyword: str):
        """Manually search for a specific keyword."""
        await bot.execute_manual_search(ctx, keyword)
        
    @bot.command(name="stop")
    async def stop_scraping(ctx):
        """Pauses the autonomous background scraper."""
        if bot.job_scraper_loop.is_running():
            bot.job_scraper_loop.stop()
            await ctx.send("🛑 **Autonomous scraping paused.** (Manual `!search` will still work)")
        else:
            await ctx.send("⚠️ The scraper is already stopped.")

    @bot.command(name="start")
    async def start_scraping(ctx):
        """Resumes the autonomous background scraper."""
        if not bot.job_scraper_loop.is_running():
            bot.job_scraper_loop.start()
            await ctx.send("▶️ **Autonomous scraping resumed.**")
        else:
            await ctx.send("⚠️ The scraper is already running.")
        
    token = os.getenv("DISCORD_TOKEN")
    if token: bot.run(token)