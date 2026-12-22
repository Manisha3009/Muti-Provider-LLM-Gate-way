"""Entry point for Vercel, which looks for a variable named `app` in this file.

On your own computer and on Render, use run.py instead.
"""

from app.setup_page import create_app_or_setup_page

app = create_app_or_setup_page()
