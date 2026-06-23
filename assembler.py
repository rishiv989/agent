import os
import shutil
import zipfile
import logging
from typing import Dict, Any, List

logger = logging.getLogger("assembler")

def build_direct_clone(job_dir: str, html_content: str) -> str:
    """Saves the rewritten HTML for a direct scrape clone."""
    html_path = os.path.join(job_dir, "index.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return html_path

def build_ai_clone(job_dir: str, design_tokens: Dict[str, Any], sections_code: List[Dict[str, str]]) -> str:
    """Assembles the final site from AI generated components."""
    # Define directories
    css_dir = os.path.join(job_dir, "css")
    js_dir = os.path.join(job_dir, "js")
    os.makedirs(css_dir, exist_ok=True)
    os.makedirs(js_dir, exist_ok=True)
    
    # 1. Generate variables.css (design tokens)
    colors = design_tokens.get("colors", {})
    fonts = design_tokens.get("fonts", ["Inter", "sans-serif"])
    font_stack = ", ".join([f"'{f}'" if " " in f else f for f in fonts])
    
    variables_css_content = ":root {\n"
    for name, value in colors.items():
        variables_css_content += f"  --{name}-color: {value};\n"
    variables_css_content += f"  --font-family: {font_stack};\n"
    variables_css_content += "}\n\n"
    variables_css_content += "* {\n  box-sizing: border-box;\n  margin: 0;\n  padding: 0;\n}\n"
    variables_css_content += "body {\n  font-family: var(--font-family);\n  background-color: var(--background-color, #ffffff);\n  color: var(--text-color, #333333);\n  line-height: 1.6;\n}\n"
    
    with open(os.path.join(css_dir, "variables.css"), "w", encoding="utf-8") as f:
        f.write(variables_css_content)
        
    # 2. Assemble main.css and main.js and sections HTML
    main_css_parts = []
    main_js_parts = []
    html_sections = []
    
    # Add Google Fonts link if custom fonts are detected
    google_fonts_import = ""
    font_names = [f for f in fonts if f.lower() not in ["sans-serif", "serif", "monospace"]]
    if font_names:
        font_query = "|".join([f.replace(" ", "+") for f in font_names])
        google_fonts_import = f'<link rel="preconnect" href="https://fonts.googleapis.com">\n<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n<link href="https://fonts.googleapis.com/css2?family={font_query}:wght@300;400;500;600;700&display=swap" rel="stylesheet">\n'

    for section in sections_code:
        html_sections.append(section.get("html", ""))
        if section.get("css"):
            main_css_parts.append(section.get("css"))
        if section.get("js"):
            main_js_parts.append(section.get("js"))
            
    # Write main.css
    with open(os.path.join(css_dir, "main.css"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(main_css_parts))
        
    # Write main.js
    with open(os.path.join(js_dir, "main.js"), "w", encoding="utf-8") as f:
        f.write("\n\n".join(main_js_parts))
        
    # 3. Assemble index.html
    html_body = "\n".join(html_sections)
    
    index_html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Cloned Website</title>
    {google_fonts_import}
    <link rel="stylesheet" href="css/variables.css">
    <link rel="stylesheet" href="css/main.css">
</head>
<body>
    {html_body}
    <script src="js/main.js"></script>
</body>
</html>"""

    index_path = os.path.join(job_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(index_html_content)
        
    return index_path

def create_clone_zip(job_dir: str, zip_output_path: str) -> str:
    """Compresses the job folder into a single ZIP archive, excluding any existing zip."""
    # Ensure directory containing output ZIP exists
    os.makedirs(os.path.dirname(zip_output_path), exist_ok=True)
    
    # Create the zip archive
    shutil.make_archive(zip_output_path.replace(".zip", ""), 'zip', job_dir)
    return zip_output_path

def create_readme(job_dir: str, url: str, clone_mode: str):
    """Creates a simple README file in the clone directory."""
    readme_path = os.path.join(job_dir, "README.md")
    content = f"""# Cloned Website

This is an offline website copy cloned using the **Website Cloning AI Agent**.

- **Target URL:** {url}
- **Clone Mode:** {clone_mode}
- **Generated On:** 2026-06-09

## Folder Structure

- `index.html` - The main page file.
- `assets/` - Static assets directory.
  - `images/` - Downloaded local images.
  - `fonts/` - Downloaded local web fonts.
"""
    if clone_mode == "AI Reconstruct":
        content += """  - `css/` - Local CSS (main styling and design variables).
  - `js/` - Local interactions script.
"""
    else:
        content += """  - `css/` - Downloaded CSS stylesheets.
  - `js/` - Downloaded JavaScript files.
"""

    with open(readme_path, "w", encoding="utf-8") as f:
        f.write(content)
