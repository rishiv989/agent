import os
import uuid
import logging
import asyncio
import sys
from urllib.parse import urlparse

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from typing import Dict, Any, List
from fastapi import FastAPI, BackgroundTasks, HTTPException, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv, set_key

# Load environment variables
dotenv_path = os.path.join(os.path.dirname(__file__), ".env")
load_dotenv(dotenv_path)

# Configure logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("main")

app = FastAPI(title="Website Cloning AI Agent")

# CORS middleware configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory storage for jobs and active settings
jobs_db: Dict[str, Dict[str, Any]] = {}
active_settings: Dict[str, str] = {
    "GEMINI_API_KEY": os.getenv("GEMINI_API_KEY", ""),
    "ANTHROPIC_API_KEY": os.getenv("ANTHROPIC_API_KEY", ""),
    "LLM_PROVIDER": os.getenv("LLM_PROVIDER", "gemini"),
}

# Directories configuration
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DIST_DIR = os.path.join(BASE_DIR, "dist")
CLONES_DIR = os.path.join(DIST_DIR, "clones")
STATIC_DIR = os.path.join(BASE_DIR, "static")

# Ensure directories exist
os.makedirs(CLONES_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

class CloneRequest(BaseModel):
    url: str
    mode: str = "direct"  # "direct" or "ai"
    llm_provider: str = "gemini"

class SettingsRequest(BaseModel):
    gemini_key: str
    anthropic_key: str
    llm_provider: str

def add_job_log(job_id: str, message: str):
    logger.info(f"[Job {job_id}] {message}")
    if job_id in jobs_db:
        jobs_db[job_id]["logs"].append(message)

# Import crawler/assembler modules inside task to avoid import locks
async def run_cloning_pipeline(job_id: str, url: str, mode: str):
    job_dir = os.path.join(DIST_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    
    try:
        from scraper import scrape_page
        from assets import AssetDownloader
        from assembler import build_direct_clone, build_ai_clone, create_clone_zip, create_readme
        from ai_engine import AIEngine
        
        # Helper logging callback
        def log_cb(msg: str):
            add_job_log(job_id, msg)
            
        jobs_db[job_id]["status"] = "scraping"
        
        # 1. Scrape original page
        scraped_data = await scrape_page(url, log_cb)
        
        # 2. Download assets & rewrite links
        jobs_db[job_id]["status"] = "assets_download"
        downloader = AssetDownloader(
            job_id=job_id, 
            base_dir=job_dir, 
            base_url=scraped_data["final_url"], 
            log_callback=log_cb
        )
        
        rewritten_html = await downloader.run(
            html_content=scraped_data["html"],
            stylesheets=scraped_data["stylesheets"],
            scripts=scraped_data["scripts"],
            images=scraped_data["images"]
        )
        
        # 3. Handle structure generation based on mode
        if mode == "ai":
            jobs_db[job_id]["status"] = "ai_analysis"
            ai = AIEngine(settings=active_settings, log_callback=log_cb)
            
            # Extract design tokens (colors, fonts)
            design_tokens = await ai.extract_design_tokens(rewritten_html)
            log_cb(f"Extracted design colors: {design_tokens.get('colors')}")
            
            # Analyze section structure
            sections = await ai.analyze_layout(rewritten_html)
            
            # Generate code for each section
            jobs_db[job_id]["status"] = "ai_generation"
            sections_code = []
            theme_vars = "\n".join([f"--{name}-color: {val};" for name, val in design_tokens.get("colors", {}).items()])
            
            for section in sections:
                code = await ai.generate_section_code(section, theme_vars)
                sections_code.append(code)
                
            # Build AI site
            jobs_db[job_id]["status"] = "assembling"
            log_cb("Assembling generated sections into final code bundle...")
            build_ai_clone(job_dir, design_tokens, sections_code)
            create_readme(job_dir, url, "AI Reconstruct")
        else:
            # Direct Scrape assembly
            jobs_db[job_id]["status"] = "assembling"
            log_cb("Assembling downloaded files into offline clone package...")
            build_direct_clone(job_dir, rewritten_html)
            create_readme(job_dir, url, "Direct Scrape")
            
        # 4. Zip output
        zip_file_name = f"clone_{job_id}.zip"
        zip_path = os.path.join(CLONES_DIR, zip_file_name)
        
        log_cb("Compressing clone contents into a ZIP file...")
        create_clone_zip(job_dir, zip_path)
        
        jobs_db[job_id]["status"] = "completed"
        jobs_db[job_id]["download_url"] = f"/api/jobs/{job_id}/download"
        log_cb("Cloning job finished successfully!")
        
        # Clean up the unzipped directory to save server space, keeping only the ZIP
        try:
            shutil_path = os.path.join(DIST_DIR, job_id)
            if os.path.exists(shutil_path):
                import shutil
                shutil.rmtree(shutil_path)
                logger.info(f"Cleaned up directory {shutil_path}")
        except Exception as ex:
            logger.warning(f"Failed to clean up unzipped directory: {ex}")
            
    except Exception as e:
        logger.exception(f"Pipeline error for job {job_id}")
        log_cb(f"CRITICAL ERROR: {str(e)}")
        jobs_db[job_id]["status"] = "failed"

@app.post("/api/clone")
async def start_clone(req: CloneRequest, background_tasks: BackgroundTasks):
    if not req.url:
        raise HTTPException(status_code=400, detail="URL is required")
        
    # Standardize URL protocol
    url = req.url.strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url
        
    # Generate job ID and structure
    job_id = str(uuid.uuid4())[:12]
    jobs_db[job_id] = {
        "id": job_id,
        "url": url,
        "mode": req.mode,
        "status": "queued",
        "logs": [],
        "download_url": None,
        "created_at": asyncio.get_event_loop().time()
    }
    
    add_job_log(job_id, f"Cloning request queued for URL: {url} [Mode: {req.mode}]")
    
    # Launch pipeline as background task
    background_tasks.add_task(run_cloning_pipeline, job_id, url, req.mode)
    
    return jobs_db[job_id]

@app.get("/api/jobs")
async def get_jobs():
    # Return jobs sorted by creation time descending
    sorted_jobs = sorted(jobs_db.values(), key=lambda x: x.get("created_at", 0), reverse=True)
    return sorted_jobs

@app.get("/api/jobs/{job_id}/logs")
async def get_job_logs(job_id: str):
    if job_id not in jobs_db:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": jobs_db[job_id]["status"], "logs": jobs_db[job_id]["logs"]}

@app.get("/api/jobs/{job_id}/download")
async def download_job_zip(job_id: str):
    zip_path = os.path.join(CLONES_DIR, f"clone_{job_id}.zip")
    if not os.path.exists(zip_path):
        raise HTTPException(status_code=404, detail="Download file not found. Cloning may have failed or was not completed.")
        
    original_url = jobs_db.get(job_id, {}).get("url", "website")
    parsed = urlparse(original_url)
    clean_domain = parsed.netloc.replace(".", "_") or "clone"
    
    return FileResponse(
        path=zip_path,
        filename=f"clone_{clean_domain}_{job_id}.zip",
        media_type="application/zip"
    )

@app.get("/api/settings")
async def get_settings():
    # Hide key details for security
    def mask_key(k: str) -> str:
        return f"{k[:4]}...{k[-4:]}" if len(k) > 8 else ("*****" if k else "")
        
    return {
        "GEMINI_API_KEY": mask_key(active_settings["GEMINI_API_KEY"]),
        "ANTHROPIC_API_KEY": mask_key(active_settings["ANTHROPIC_API_KEY"]),
        "LLM_PROVIDER": active_settings["LLM_PROVIDER"],
        "gemini_configured": bool(active_settings["GEMINI_API_KEY"]),
        "anthropic_configured": bool(active_settings["ANTHROPIC_API_KEY"]),
    }

@app.post("/api/settings")
async def update_settings(req: SettingsRequest):
    # If the payload is empty string/stars, keep the existing API key
    if req.gemini_key and not req.gemini_key.startswith("***"):
        active_settings["GEMINI_API_KEY"] = req.gemini_key
        set_key(dotenv_path, "GEMINI_API_KEY", req.gemini_key)
        
    if req.anthropic_key and not req.anthropic_key.startswith("***"):
        active_settings["ANTHROPIC_API_KEY"] = req.anthropic_key
        set_key(dotenv_path, "ANTHROPIC_API_KEY", req.anthropic_key)
        
    active_settings["LLM_PROVIDER"] = req.llm_provider
    set_key(dotenv_path, "LLM_PROVIDER", req.llm_provider)
    
    return {"status": "success", "message": "Settings updated successfully"}

# Mount frontend static files
# Make sure index.html can be served at the root
@app.get("/")
async def serve_index():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return JSONResponse(status_code=404, content={"message": "Frontend static file index.html not found"})

app.mount("/", StaticFiles(directory=STATIC_DIR), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
