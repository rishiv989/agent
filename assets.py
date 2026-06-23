import os
import re
import httpx
import asyncio
import logging
from typing import Dict, List, Tuple, Callable
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup

logger = logging.getLogger("assets")

# Regular expression to find url(...) references inside CSS
CSS_URL_REGEX = re.compile(r'url\((?:\'|")?([^\)\'"]+)(?:\'|")?\)')

class AssetDownloader:
    def __init__(self, job_id: str, base_dir: str, base_url: str, log_callback: Callable[[str], None]):
        self.job_id = job_id
        self.base_dir = base_dir
        self.base_url = base_url
        self.log_callback = log_callback
        
        # Define assets subdirectories
        self.assets_root = os.path.join(base_dir, "assets")
        self.css_dir = os.path.join(self.assets_root, "css")
        self.js_dir = os.path.join(self.assets_root, "js")
        self.img_dir = os.path.join(self.assets_root, "images")
        self.font_dir = os.path.join(self.assets_root, "fonts")
        
        # Ensure directories exist
        for d in [self.css_dir, self.js_dir, self.img_dir, self.font_dir]:
            os.makedirs(d, exist_ok=True)
            
        # Map of original URL -> local relative path
        self.url_map: Dict[str, str] = {}
        
    def _get_safe_filename(self, url: str, default_ext: str = "") -> str:
        parsed = urlparse(url)
        path = parsed.path
        # Get last segment of path
        filename = os.path.basename(path)
        
        # Remove query parameters or hash from segment
        filename = filename.split("?")[0].split("#")[0]
        
        if not filename:
            import uuid
            filename = f"asset_{uuid.uuid4().hex[:8]}{default_ext}"
            
        # Clean invalid filename characters
        filename = re.sub(r'[\\/*?:"<>|]', "_", filename)
        
        # Ensure extension if missing
        if default_ext and not os.path.splitext(filename)[1]:
            filename = f"{filename}{default_ext}"
            
        return filename

    async def download_file(self, client: httpx.AsyncClient, url: str, dest_path: str) -> bool:
        try:
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": self.base_url
            }
            # Follow redirects up to 3 times
            async with client.stream("GET", url, headers=headers, follow_redirects=True, timeout=15.0) as response:
                if response.status_code != 200:
                    self.log_callback(f"Failed downloading {url} (HTTP {response.status_code})")
                    return False
                
                with open(dest_path, "wb") as f:
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        f.write(chunk)
            return True
        except Exception as e:
            self.log_callback(f"Error downloading {url}: {str(e)}")
            return False

    async def process_css_content(self, client: httpx.AsyncClient, css_path: str, css_url: str):
        """Parse CSS to find background images, fonts, and sub-assets, download them, and update references."""
        try:
            with open(css_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception as e:
            logger.error(f"Failed to read CSS file {css_path}: {e}")
            return

        urls_found = CSS_URL_REGEX.findall(content)
        if not urls_found:
            return

        updated_content = content
        download_tasks = []
        url_replacements = []

        for sub_url in set(urls_found):
            # Ignore data URIs or absolute protocols like chrome-extension://
            if sub_url.startswith("data:") or sub_url.startswith("chrome-extension:") or sub_url.startswith("about:"):
                continue
                
            absolute_sub_url = urljoin(css_url, sub_url)
            
            # Decide folder and ext
            parsed_sub = urlparse(absolute_sub_url)
            sub_path = parsed_sub.path.lower()
            
            # Group into fonts vs images
            is_font = any(ext in sub_path for ext in [".woff", ".woff2", ".ttf", ".eot", ".otf"])
            if is_font:
                folder = self.font_dir
                local_rel = "../fonts"
                default_ext = ".woff2"
            else:
                folder = self.img_dir
                local_rel = "../images"
                default_ext = ".png"
                
            safe_name = self._get_safe_filename(absolute_sub_url, default_ext)
            local_dest = os.path.join(folder, safe_name)
            local_url_ref = f"{local_rel}/{safe_name}"
            
            # Add to download queue if not already downloaded
            if absolute_sub_url not in self.url_map:
                self.url_map[absolute_sub_url] = local_url_ref
                download_tasks.append(self.download_file(client, absolute_sub_url, local_dest))
                
            url_replacements.append((sub_url, local_url_ref))

        if download_tasks:
            await asyncio.gather(*download_tasks)

        # Replace original references in the css content
        for original, relative_path in url_replacements:
            # Escape original for simple string replacement safely
            updated_content = updated_content.replace(original, relative_path)

        try:
            with open(css_path, "w", encoding="utf-8") as f:
                f.write(updated_content)
        except Exception as e:
            logger.error(f"Failed to write updated CSS to {css_path}: {e}")

    async def run(self, html_content: str, stylesheets: List[str], scripts: List[str], images: List[str]) -> str:
        self.log_callback("Starting asset collector...")
        
        soup = BeautifulSoup(html_content, "html.parser")
        
        # Keep track of parallel downloads
        download_jobs = []
        css_processes = []
        
        async with httpx.AsyncClient() as client:
            # 1. Download Stylesheets
            self.log_callback(f"Processing {len(stylesheets)} stylesheet links...")
            for css_url in stylesheets:
                if css_url in self.url_map:
                    continue
                safe_name = self._get_safe_filename(css_url, ".css")
                local_path = os.path.join(self.css_dir, safe_name)
                self.url_map[css_url] = f"assets/css/{safe_name}"
                
                # Queue download
                download_jobs.append((css_url, local_path, "css"))
                
            # 2. Download Scripts
            self.log_callback(f"Processing {len(scripts)} javascript files...")
            for js_url in scripts:
                if js_url in self.url_map:
                    continue
                # Ignore tracking scripts or CDNs that are too large or analytics
                if any(x in js_url for x in ["googletagmanager", "google-analytics", "facebook.net", "mixpanel", "hotjar"]):
                    self.log_callback(f"Skipping analytics/tracker script: {js_url}")
                    continue
                    
                safe_name = self._get_safe_filename(js_url, ".js")
                local_path = os.path.join(self.js_dir, safe_name)
                self.url_map[js_url] = f"assets/js/{safe_name}"
                download_jobs.append((js_url, local_path, "js"))
                
            # 3. Download Images
            self.log_callback(f"Processing {len(images)} image tags...")
            for img_url in images:
                if img_url in self.url_map:
                    continue
                if img_url.startswith("data:"):
                    continue
                
                safe_name = self._get_safe_filename(img_url, ".png")
                local_path = os.path.join(self.img_dir, safe_name)
                self.url_map[img_url] = f"assets/images/{safe_name}"
                download_jobs.append((img_url, local_path, "img"))
                
            # Download all in parallel batches of 10 to avoid overwhelming network/server
            sem = asyncio.Semaphore(10)
            
            async def worker(url, path, file_type):
                async with sem:
                    success = await self.download_file(client, url, path)
                    if success and file_type == "css":
                        # Further process CSS files to find internal fonts/images
                        css_processes.append(self.process_css_content(client, path, url))

            self.log_callback(f"Downloading {len(download_jobs)} asset files concurrently...")
            tasks = [worker(url, path, ftype) for url, path, ftype in download_jobs]
            await asyncio.gather(*tasks)
            
            # Wait for all CSS internal assets downloads
            if css_processes:
                self.log_callback(f"Processing internal assets for {len(css_processes)} CSS files...")
                await asyncio.gather(*css_processes)

        # 4. Rewrite URL links in the scraped HTML
        self.log_callback("Rewriting asset references inside HTML content...")
        
        # Rewrite links (<link rel="stylesheet">)
        for link in soup.find_all("link", rel="stylesheet"):
            href = link.get("href")
            if href:
                abs_href = urljoin(self.base_url, href)
                if abs_href in self.url_map:
                    link["href"] = self.url_map[abs_href]
                elif href in self.url_map:
                    link["href"] = self.url_map[href]
                    
        # Rewrite scripts (<script src="...">)
        for script in soup.find_all("script"):
            src = script.get("src")
            if src:
                abs_src = urljoin(self.base_url, src)
                if abs_src in self.url_map:
                    script["src"] = self.url_map[abs_src]
                elif src in self.url_map:
                    script["src"] = self.url_map[src]
                # If script is tracker/analytics, comment it out or delete it to make it clean
                if any(x in (src or "") for x in ["googletagmanager", "google-analytics", "facebook.net", "mixpanel", "hotjar"]):
                    script.decompose()
                    
        # Rewrite image tags (<img src="..." data-src="...">)
        for img in soup.find_all("img"):
            src = img.get("src")
            data_src = img.get("data-src")
            
            # Handle standard src
            if src:
                abs_src = urljoin(self.base_url, src)
                if abs_src in self.url_map:
                    img["src"] = self.url_map[abs_src]
                elif src in self.url_map:
                    img["src"] = self.url_map[src]
            
            # Handle lazy loaded src (common in modern landing pages)
            if data_src:
                abs_data = urljoin(self.base_url, data_src)
                if abs_data in self.url_map:
                    img["src"] = self.url_map[abs_data]
                    img["data-src"] = self.url_map[abs_data]
                    
        # Rewrite background images in style tags or attributes
        for tag in soup.find_all(style=True):
            style_content = tag.get("style")
            matches = CSS_URL_REGEX.findall(style_content)
            for m in matches:
                if m.startswith("data:"):
                    continue
                abs_m = urljoin(self.base_url, m)
                if abs_m in self.url_map:
                    style_content = style_content.replace(m, self.url_map[abs_m])
            tag["style"] = style_content
            
        self.log_callback("All HTML asset paths rewritten.")
        return str(soup)
