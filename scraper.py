import asyncio
import logging
from typing import Callable, Dict, Any, List
from urllib.parse import urljoin
from playwright.async_api import async_playwright

logger = logging.getLogger("scraper")

async def scrape_page(url: str, log_callback: Callable[[str], None]) -> Dict[str, Any]:
    log_callback(f"Starting browser to scrape URL: {url}")
    
    async with async_playwright() as p:
        log_callback("Launching headless Chromium...")
        # Use standard viewport and user-agent to look like a real browser
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 800}
        )
        
        page = await context.new_page()
        
        # Enable console log forwarding for debug
        page.on("console", lambda msg: logger.debug(f"Browser Console: {msg.text}"))
        
        log_callback(f"Navigating to {url}...")
        try:
            response = await page.goto(url, wait_until="load", timeout=45000)
            if not response:
                raise Exception("Failed to load page: No response received")
            log_callback(f"Page loaded with HTTP status {response.status}")
        except Exception as e:
            log_callback(f"Failed to load page: {str(e)}")
            await browser.close()
            raise e
            
        # Wait a bit for initial scripts to run
        await page.wait_for_timeout(2000)
        
        # Attempt to dismiss cookie banner / consent popups
        log_callback("Checking for cookie consent popups to dismiss...")
        try:
            selectors = [
                "button:has-text('Accept')", 
                "button:has-text('Accept All')", 
                "button:has-text('Allow All')", 
                "button:has-text('Agree')", 
                "button:has-text('Consent')",
                "button:has-text('OK')",
                "a:has-text('Accept')"
            ]
            for selector in selectors:
                buttons = page.locator(selector)
                count = await buttons.count()
                dismissed = False
                for i in range(count):
                    btn = buttons.nth(i)
                    if await btn.is_visible():
                        await btn.click(timeout=1500)
                        log_callback(f"Dismissed cookie consent banner using: '{selector}'")
                        dismissed = True
                        await page.wait_for_timeout(1000)
                        break
                if dismissed:
                    break
        except Exception as ex:
            logger.debug(f"Consent dismissal check failed/skipped: {ex}")
            
        # Programmatically scroll to trigger lazy-loaded images and dynamic content
        log_callback("Scrolling page to trigger lazy loading of assets...")
        try:
            # Scroll down slowly in increments
            for i in range(5):
                scroll_height = await page.evaluate("document.body.scrollHeight")
                target = (scroll_height / 5) * (i + 1)
                await page.evaluate(f"window.scrollTo(0, {target})")
                await page.wait_for_timeout(500)
            
            # Scroll back to top
            await page.evaluate("window.scrollTo(0, 0)")
            await page.wait_for_timeout(1000)
            log_callback("Scrolling complete.")
        except Exception as ex:
            log_callback(f"Failed to scroll page: {ex}")
            
        # Get final redirect URL if any
        final_url = page.url
        if final_url != url:
            log_callback(f"Followed redirects to final URL: {final_url}")
            
        # Extract basic page properties
        title = await page.title()
        html_content = await page.content()
        
        # Extract page metadata
        meta_tags = []
        try:
            metas = await page.locator("meta").all()
            for meta in metas:
                name = await meta.get_attribute("name") or await meta.get_attribute("property")
                content = await meta.get_attribute("content")
                if name or content:
                    meta_tags.append({"name": name, "content": content})
        except Exception as ex:
            logger.warning(f"Failed to extract metadata: {ex}")
            
        # Parse CSS stylesheets and Script tags
        stylesheets = []
        scripts = []
        images = []
        
        # Extract style tags (inline) and link tags (external stylesheet)
        try:
            links = await page.locator("link[rel='stylesheet']").all()
            for link in links:
                href = await link.get_attribute("href")
                if href:
                    stylesheets.append(urljoin(final_url, href))
        except Exception as ex:
            logger.warning(f"Failed to extract external stylesheets: {ex}")
            
        # Extract script tags
        try:
            script_elems = await page.locator("script").all()
            for script in script_elems:
                src = await script.get_attribute("src")
                if src:
                    scripts.append(urljoin(final_url, src))
        except Exception as ex:
            logger.warning(f"Failed to extract scripts: {ex}")
            
        # Extract image tags
        try:
            img_elems = await page.locator("img").all()
            for img in img_elems:
                src = await img.get_attribute("src") or await img.get_attribute("data-src")
                if src:
                    images.append(urljoin(final_url, src))
        except Exception as ex:
            logger.warning(f"Failed to extract images: {ex}")
            
        log_callback(f"Scrape completed successfully. Title: '{title}'")
        await browser.close()
        
        return {
            "url": url,
            "final_url": final_url,
            "title": title,
            "html": html_content,
            "metadata": meta_tags,
            "stylesheets": list(set(stylesheets)),
            "scripts": list(set(scripts)),
            "images": list(set(images))
        }
