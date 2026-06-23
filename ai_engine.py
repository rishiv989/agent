import json
import logging
import re
from typing import Dict, Any, List, Callable, Optional
from bs4 import BeautifulSoup

logger = logging.getLogger("ai_engine")

def clean_html_for_llm(html: str) -> str:
    """Strip unnecessary bloat (heavy SVG paths, inline images, scripts, style blocks) to reduce tokens."""
    soup = BeautifulSoup(html, "html.parser")
    
    # Remove script and style blocks
    for element in soup(["script", "style", "noscript", "iframe", "svg"]):
        element.decompose()
        
    # Remove comments
    for comment in soup.find_all(string=lambda text: isinstance(text, str) and text.startswith("<!--")):
        comment.extract()
        
    # Clean attributes that are heavy
    for tag in soup.find_all(True):
        # Remove base64 image strings or inline styles that are extremely long
        attrs_to_remove = []
        for attr, value in tag.attrs.items():
            if isinstance(value, str) and (len(value) > 200 or value.startswith("data:image")):
                attrs_to_remove.append(attr)
        for attr in attrs_to_remove:
            del tag[attr]
            
    # Return compact HTML text
    cleaned_html = soup.prettify()
    # Replace multiple newlines
    cleaned_html = re.sub(r'\n\s*\n', '\n', cleaned_html)
    return cleaned_html[:50000] # Limit to 50k characters to prevent huge token costs

class AIEngine:
    def __init__(self, settings: Dict[str, str], log_callback: Callable[[str], None]):
        self.settings = settings
        self.log_callback = log_callback
        
    async def _call_gemini(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        api_key = self.settings.get("GEMINI_API_KEY")
        if not api_key:
            raise ValueError("Gemini API key is not configured.")
            
        self.log_callback("Calling Gemini API...")
        # Since we use google-genai, we can load it dynamically or use official client import
        from google import genai
        from google.genai import types
        
        # Async run in executor as google-genai is synchronous
        import asyncio
        from functools import partial
        
        def run_call():
            client = genai.Client(api_key=api_key)
            config = types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.2,
            )
            if json_mode:
                config.response_mime_type = "application/json"
            
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=user_prompt,
                config=config
            )
            return response.text
            
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, run_call)

    async def _call_claude(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        api_key = self.settings.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise ValueError("Anthropic API key is not configured.")
            
        self.log_callback("Calling Anthropic Claude API...")
        import anthropic
        
        client = anthropic.AsyncAnthropic(api_key=api_key)
        
        # In JSON mode, we append a instruction to end or system prompt
        if json_mode:
            system_prompt += "\nResponse must be a valid JSON object/array and nothing else."
            
        message = await client.messages.create(
            model="claude-3-5-sonnet-20241022",
            max_tokens=4000,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
            temperature=0.2
        )
        return message.content[0].text

    async def generate_response(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        provider = self.settings.get("LLM_PROVIDER", "gemini").lower()
        
        if provider == "claude" or (provider == "gemini" and not self.settings.get("GEMINI_API_KEY") and self.settings.get("ANTHROPIC_API_KEY")):
            return await self._call_claude(system_prompt, user_prompt, json_mode)
        else:
            return await self._call_gemini(system_prompt, user_prompt, json_mode)

    async def analyze_layout(self, html: str) -> List[Dict[str, Any]]:
        self.log_callback("Analyzing page structure using AI...")
        cleaned_html = clean_html_for_llm(html)
        
        system_prompt = (
            "You are a web design expert. Given the outline HTML structure of a website page, "
            "identify the semantic parts/sections of this page (e.g. Header/Navbar, Hero, Features Grid, "
            "Pricing Table, Testimonials, Footer, FAQ, etc.).\n"
            "Return a JSON array of sections. Do not include markdown code block formatting in your response. "
            "Return ONLY the JSON array. Output format:\n"
            "[\n"
            "  {\n"
            "    \"id\": \"navbar\",\n"
            "    \"name\": \"Navigation Bar\",\n"
            "    \"description\": \"Describe the layout and content of this section\",\n"
            "    \"key_elements\": [\"logo\", \"links\", \"cta-button\"],\n"
            "    \"visual_style\": \"sticky, transparent background with glassmorphism on scroll\"\n"
            "  }\n"
            "]"
        )
        
        user_prompt = f"Here is the cleaned HTML structure of the target page:\n\n{cleaned_html}"
        
        result_text = await self.generate_response(system_prompt, user_prompt, json_mode=True)
        
        # Clean JSON blocks if LLM returns markdown blocks anyway
        if "```json" in result_text:
            result_text = result_text.split("```json")[1].split("```")[0].strip()
        elif "```" in result_text:
            result_text = result_text.split("```")[1].split("```")[0].strip()
            
        try:
            sections = json.loads(result_text)
            self.log_callback(f"AI identified {len(sections)} sections in the page.")
            return sections
        except Exception as e:
            self.log_callback(f"Failed to parse AI structure response. Raw response: {result_text[:200]}...")
            raise e

    async def generate_section_code(self, section: Dict[str, Any], theme_vars: str) -> Dict[str, str]:
        section_name = section.get("name", "Section")
        self.log_callback(f"Generating code for section: {section_name}...")
        
        system_prompt = (
            "You are an expert frontend engineer. You write beautiful, semantic HTML and clean, modern CSS.\n"
            "Guidelines:\n"
            "- Use CSS variables defined in :root (like --primary-color, --font-family) for consistent styling.\n"
            "- Make layouts responsive (mobile-first, utilizing flexbox or grid).\n"
            "- Write modern styling with nice padding, letter spacing, subtle shadow/glow, and transitions.\n"
            "- Output structure as a JSON object containing keys: 'html', 'css', 'js'.\n"
            "- Ensure the HTML is inside a container matching the section ID.\n"
            "- Output ONLY a JSON block, no explanations."
        )
        
        user_prompt = (
            f"Generate HTML, CSS, and optional JS for the following section:\n"
            f"Name: {section_name}\n"
            f"Description: {section.get('description')}\n"
            f"Key Elements: {section.get('key_elements')}\n"
            f"Visual Style: {section.get('visual_style')}\n\n"
            f"Global CSS context (use these variables if applicable):\n{theme_vars}\n\n"
            f"Format response as standard JSON: \n"
            f"{{\n"
            f"  \"html\": \"<!-- HTML structure -->\",\n"
            f"  \"css\": \"/* Section specific CSS */\",\n"
            f"  \"js\": \"/* Dynamic scripts (if required for menus, tabs, etc.) */\"\n"
            f"}}"
        )
        
        response_text = await self.generate_response(system_prompt, user_prompt, json_mode=True)
        
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
        elif "```" in response_text:
            response_text = response_text.split("```")[1].split("```")[0].strip()
            
        try:
            return json.loads(response_text)
        except Exception as e:
            logger.error(f"Failed to parse section code: {e}. Raw: {response_text}")
            return {
                "html": f"<section id='{section.get('id', 'sec')}'><h2>{section_name}</h2></section>",
                "css": f"#{section.get('id', 'sec')} {{ padding: 60px 20px; text-align: center; }}",
                "js": ""
            }

    async def extract_design_tokens(self, html: str) -> Dict[str, Any]:
        self.log_callback("Analyzing visual color scheme and typography...")
        cleaned_html = clean_html_for_llm(html)
        
        system_prompt = (
            "You are a visual design analyzer. Based on the website DOM, extract a premium design system palette.\n"
            "Define appropriate variables like primary, secondary, background, surface, text, accents, and base font-family.\n"
            "Ensure the colors form a visually appealing, premium layout (use modern hex codes).\n"
            "Return a JSON object containing keys: 'colors' (dict of name -> value), 'fonts' (list of font names).\n"
            "Return ONLY JSON."
        )
        
        user_prompt = f"HTML DOM:\n{cleaned_html}"
        
        response_text = await self.generate_response(system_prompt, user_prompt, json_mode=True)
        
        if "```json" in response_text:
            response_text = response_text.split("```json")[1].split("```")[0].strip()
            
        try:
            return json.loads(response_text)
        except Exception:
            return {
                "colors": {
                    "primary": "#0f172a",
                    "secondary": "#3b82f6",
                    "background": "#020617",
                    "text": "#f8fafc",
                    "accent": "#06b6d4"
                },
                "fonts": ["Outfit", "Inter", "sans-serif"]
            }
