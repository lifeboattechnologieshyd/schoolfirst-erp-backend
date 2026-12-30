"""
PDF helpers (WeasyPrint): render a Django template to PDF and save it to storage.
"""
import uuid
from urllib.parse import urlparse

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.template.loader import render_to_string
from weasyprint import HTML
from weasyprint.urls import URLFetcher


class SafeURLFetcher(URLFetcher):
    """Only load images/CSS from our own storage host (MEDIA_URL) and data: URIs."""

    def __init__(self, **kwargs):
        super().__init__(timeout=10, allow_redirects=False, **kwargs)
        hosts = {urlparse(settings.MEDIA_URL).hostname}
        hosts.update(getattr(settings, "PDF_ALLOWED_HOSTS", []))
        self.allowed_hosts = {host for host in hosts if host}

    def fetch(self, url, headers=None):
        parsed = urlparse(url)

        if parsed.scheme == "data":
            return super().fetch(url, headers)

        if parsed.scheme in ("http", "https") and parsed.hostname in self.allowed_hosts:
            return super().fetch(url, headers)

        raise ValueError(f"Blocked URL in PDF: {url}")


def render_pdf(template_name, context, base_url=None):
    """Render a Django template (templates/...) to PDF bytes."""
    html = render_to_string(template_name, context)
    return HTML(
        string=html,
        base_url=base_url,
        url_fetcher=SafeURLFetcher(),
    ).write_pdf()


def save_pdf(pdf_bytes, folder, filename):
    """Save PDF bytes to default storage (S3/MinIO) and return its public URL."""
    path = default_storage.save(
        f"{folder.strip('/')}/{filename}_{uuid.uuid4().hex[:8]}.pdf",
        ContentFile(pdf_bytes),
    )
    return settings.MEDIA_URL + path