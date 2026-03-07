#!/usr/bin/env python3
"""
Media Scraper - Playwright Edition V2 (Production-Hardened)
Copyright-Free Media Collection Tool (Part of AI Toolkit)

V2 IMPROVEMENTS:
- Multi-selector fallback strategy (survives site changes)
- Health check integration (monitors scraper status)
- Detailed logging (track which selectors work)
- Graceful degradation (continues if one source fails)
- Performance metrics (track scrape duration, success rates)
- Database health tracking (trending over time)

INSTALLATION:
    pip install playwright pillow imagehash
    playwright install chromium
    
    # Optional for auto-labeling and quality
    pip install torch open-clip-torch opencv-python numpy
"""

import json
import os
import sys
import time
import sqlite3
import logging
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Optional, List, Dict, Any, Tuple
from urllib.parse import quote_plus
import re

# Core dependencies
try:
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
    from PIL import Image
    import imagehash
    HAS_CORE = True
except ImportError:
    HAS_CORE = False
    print("ERROR: Missing core dependencies. Install with:")
    print("  pip install playwright pillow imagehash")
    print("  playwright install chromium")
    sys.exit(1)

# Optional: CLIP for auto-labeling
try:
    import torch
    import open_clip
    HAS_CLIP = True
except ImportError:
    HAS_CLIP = False

# Optional: Quality metrics
try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


# =============================================================================
# Logging Configuration
# =============================================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler('media_scraper.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# =============================================================================
# Configuration
# =============================================================================

DEFAULT_CONFIG = {
    "output_dir": "./MediaLibrary",
    "batch_size": 50,
    "scroll_pause": 1.5,  # seconds between scrolls for lazy-loaded content
    "page_timeout": 30000,  # milliseconds
    "min_width": 800,
    "min_height": 600,
    "quality_threshold": 0.5,
    "auto_label": True,
    "organize_by": "category",  # category, quality, source, date
    "headless": True,  # Run browser in background
    "min_results_threshold": 5,  # Alert if fewer than this many images found
}

SOURCES = {
    "unsplash": {
        "name": "Unsplash",
        "base_url": "https://unsplash.com",
        "search_url": "https://unsplash.com/s/photos/{query}",
        "license": "Unsplash License (Free Commercial)",
        "types": ["photo"],
        "enabled": True,
        "expected_min": 20,  # Minimum expected results per scroll
    },
    "pexels": {
        "name": "Pexels",
        "base_url": "https://www.pexels.com",
        "search_url": "https://www.pexels.com/search/{query}/",
        "license": "Pexels License (Free Commercial)",
        "types": ["photo", "video"],
        "enabled": True,
        "expected_min": 20,
    },
    "pixabay": {
        "name": "Pixabay",
        "base_url": "https://pixabay.com",
        "search_url": "https://pixabay.com/images/search/{query}/",
        "license": "Pixabay License (Free Commercial)",
        "types": ["photo", "video", "vector"],
        "enabled": True,
        "expected_min": 15,
    },
}

# Multi-selector fallback strategy
SELECTOR_STRATEGIES = {
    "unsplash": [
        {'selector': 'img[srcset]', 'min_expected': 20, 'description': 'Primary srcset'},
        {'selector': 'img[data-srcset]', 'min_expected': 20, 'description': 'Lazy-load srcset'},
        {'selector': 'figure img', 'min_expected': 15, 'description': 'Semantic figure'},
        {'selector': 'img[src*="images.unsplash"]', 'min_expected': 10, 'description': 'URL pattern'},
    ],
    "pexels": [
        {'selector': 'article img', 'min_expected': 20, 'description': 'Article images'},
        {'selector': 'img[srcset]', 'min_expected': 20, 'description': 'Primary srcset'},
        {'selector': 'img[data-srcset]', 'min_expected': 15, 'description': 'Lazy-load srcset'},
        {'selector': 'img[src*="images.pexels"]', 'min_expected': 10, 'description': 'URL pattern'},
    ],
    "pixabay": [
        {'selector': 'img[srcset]', 'min_expected': 15, 'description': 'Primary srcset'},
        {'selector': 'img[data-lazy-srcset]', 'min_expected': 15, 'description': 'Pixabay lazy-load'},
        {'selector': 'img[src*="pixabay.com/get"]', 'min_expected': 10, 'description': 'URL pattern'},
    ],
}


# =============================================================================
# Data Models
# =============================================================================

@dataclass
class MediaItem:
    """Media item from scraping"""
    url: str
    source: str
    media_type: str = "photo"
    title: str = ""
    description: str = ""
    tags: List[str] = None
    width: int = 0
    height: int = 0
    license: str = ""
    source_page: str = ""
    scraped_at: str = ""
    downloaded: bool = False
    local_path: str = ""
    phash: str = ""  # Perceptual hash for deduplication
    quality_score: float = 0.0
    auto_labels: List[str] = None
    
    def __post_init__(self):
        if self.tags is None:
            self.tags = []
        if self.auto_labels is None:
            self.auto_labels = []
        if not self.scraped_at:
            self.scraped_at = datetime.now().isoformat()


@dataclass
class HealthCheckResult:
    """Results from scraper health check"""
    source: str
    query: str
    results_count: int
    expected_min: int
    test_duration: float
    selector_used: str
    status: str  # OK, WARNING, CRITICAL
    error_message: str = ""
    tested_at: str = ""
    
    def __post_init__(self):
        if not self.tested_at:
            self.tested_at = datetime.now().isoformat()


# =============================================================================
# Database Manager
# =============================================================================

class DatabaseManager:
    """SQLite database for tracking scraped media and health checks"""
    
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
    
    def _init_db(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS media (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                source TEXT,
                media_type TEXT,
                title TEXT,
                description TEXT,
                tags TEXT,
                width INTEGER,
                height INTEGER,
                license TEXT,
                source_page TEXT,
                scraped_at TIMESTAMP,
                downloaded INTEGER DEFAULT 0,
                local_path TEXT,
                phash TEXT,
                quality_score REAL,
                auto_labels TEXT
            );
            
            CREATE INDEX IF NOT EXISTS idx_url ON media(url);
            CREATE INDEX IF NOT EXISTS idx_source ON media(source);
            CREATE INDEX IF NOT EXISTS idx_downloaded ON media(downloaded);
            
            CREATE TABLE IF NOT EXISTS scrape_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                query TEXT,
                source TEXT,
                urls_found INTEGER,
                started_at TIMESTAMP,
                completed_at TIMESTAMP
            );
            
            CREATE TABLE IF NOT EXISTS scraper_health (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT,
                query TEXT,
                results_count INTEGER,
                expected_min INTEGER,
                test_duration REAL,
                selector_used TEXT,
                status TEXT,
                error_message TEXT,
                tested_at TIMESTAMP
            );
            
            CREATE INDEX IF NOT EXISTS idx_health_source ON scraper_health(source);
            CREATE INDEX IF NOT EXISTS idx_health_tested ON scraper_health(tested_at);
        """)
        self.conn.commit()
    
    def url_exists(self, url: str) -> bool:
        cursor = self.conn.execute("SELECT 1 FROM media WHERE url = ?", (url,))
        return cursor.fetchone() is not None
    
    def phash_exists(self, phash: str, threshold: int = 5) -> Optional[str]:
        """Check if similar image exists using perceptual hash"""
        if not phash:
            return None
        
        cursor = self.conn.execute("SELECT url, phash FROM media WHERE phash IS NOT NULL AND phash != ''")
        for row in cursor:
            try:
                existing_hash = imagehash.hex_to_hash(row['phash'])
                new_hash = imagehash.hex_to_hash(phash)
                if existing_hash - new_hash <= threshold:
                    return row['url']
            except:
                continue
        return None
    
    def add_media(self, item: MediaItem) -> bool:
        try:
            self.conn.execute("""
                INSERT OR IGNORE INTO media 
                (url, source, media_type, title, description, tags, width, height,
                 license, source_page, scraped_at, downloaded, local_path, phash,
                 quality_score, auto_labels)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                item.url, item.source, item.media_type, item.title, item.description,
                json.dumps(item.tags), item.width, item.height, item.license,
                item.source_page, item.scraped_at, int(item.downloaded), item.local_path,
                item.phash, item.quality_score, json.dumps(item.auto_labels)
            ))
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False
    
    def update_media(self, url: str, **kwargs):
        valid_fields = ['downloaded', 'local_path', 'phash', 'quality_score', 'auto_labels']
        updates = {k: v for k, v in kwargs.items() if k in valid_fields}
        
        if 'auto_labels' in updates:
            updates['auto_labels'] = json.dumps(updates['auto_labels'])
        
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
            values = list(updates.values()) + [url]
            self.conn.execute(f"UPDATE media SET {set_clause} WHERE url = ?", values)
            self.conn.commit()
    
    def get_pending_downloads(self, limit: int = None) -> List[Dict]:
        query = "SELECT * FROM media WHERE downloaded = 0"
        if limit:
            query += f" LIMIT {limit}"
        cursor = self.conn.execute(query)
        return [dict(row) for row in cursor.fetchall()]
    
    def add_health_check(self, result: HealthCheckResult) -> bool:
        """Record health check result"""
        try:
            self.conn.execute("""
                INSERT INTO scraper_health
                (source, query, results_count, expected_min, test_duration,
                 selector_used, status, error_message, tested_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                result.source, result.query, result.results_count, result.expected_min,
                result.test_duration, result.selector_used, result.status,
                result.error_message, result.tested_at
            ))
            self.conn.commit()
            return True
        except Exception as e:
            logger.error(f"Failed to record health check: {e}")
            return False
    
    def get_health_trend(self, source: str, days: int = 7) -> List[Dict]:
        """Get health check trend for a source"""
        query = """
            SELECT * FROM scraper_health 
            WHERE source = ? 
            AND tested_at >= datetime('now', '-' || ? || ' days')
            ORDER BY tested_at DESC
        """
        cursor = self.conn.execute(query, (source, days))
        return [dict(row) for row in cursor.fetchall()]
    
    def get_stats(self) -> Dict:
        stats = {}
        stats['total'] = self.conn.execute("SELECT COUNT(*) FROM media").fetchone()[0]
        stats['downloaded'] = self.conn.execute("SELECT COUNT(*) FROM media WHERE downloaded = 1").fetchone()[0]
        stats['pending'] = stats['total'] - stats['downloaded']
        
        cursor = self.conn.execute("SELECT source, COUNT(*) as count FROM media GROUP BY source")
        stats['by_source'] = {row['source']: row['count'] for row in cursor}
        
        cursor = self.conn.execute("SELECT media_type, COUNT(*) as count FROM media GROUP BY media_type")
        stats['by_type'] = {row['media_type']: row['count'] for row in cursor}
        
        # Health stats
        cursor = self.conn.execute("""
            SELECT source, status, COUNT(*) as count 
            FROM scraper_health 
            WHERE tested_at >= datetime('now', '-7 days')
            GROUP BY source, status
        """)
        stats['health_7day'] = {f"{row['source']}_{row['status']}": row['count'] for row in cursor}
        
        return stats
    
    def close(self):
        if self.conn:
            self.conn.close()


# =============================================================================
# Playwright-Based Scrapers with Fallback
# =============================================================================

class PlaywrightScraper:
    """Base class for Playwright-based scrapers with multi-selector fallback"""
    
    def __init__(self, config: dict):
        self.config = config
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
    
    def __enter__(self):
        """Context manager entry - start browser"""
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(
            headless=self.config.get('headless', True)
        )
        self.context = self.browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            user_agent='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        )
        self.page = self.context.new_page()
        self.page.set_default_timeout(self.config.get('page_timeout', 30000))
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - cleanup browser"""
        if self.page:
            self.page.close()
        if self.context:
            self.context.close()
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()
    
    def scroll_to_load_content(self, scrolls: int = 3):
        """Scroll page to trigger lazy-loaded content"""
        for i in range(scrolls):
            self.page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            time.sleep(self.config.get('scroll_pause', 1.5))
    
    def try_selectors(self, source: str) -> Tuple[List, str]:
        """
        Try multiple selector strategies until one works
        Returns: (elements, selector_used)
        """
        strategies = SELECTOR_STRATEGIES.get(source, [])
        
        for strategy in strategies:
            selector = strategy['selector']
            min_expected = strategy['min_expected']
            
            try:
                elements = self.page.query_selector_all(selector)
                
                if len(elements) >= min_expected:
                    logger.info(f"[{source}] ✓ Selector '{selector}' worked: {len(elements)} elements")
                    return elements, selector
                else:
                    logger.warning(f"[{source}] ⚠ Selector '{selector}' found only {len(elements)} (expected {min_expected}+)")
            
            except Exception as e:
                logger.warning(f"[{source}] ✗ Selector '{selector}' failed: {e}")
                continue
        
        # Fallback: return whatever we got from last attempt
        logger.error(f"[{source}] All selectors failed, using last attempt")
        return elements if elements else [], strategies[-1]['selector'] if strategies else "none"
    
    def extract_image_url(self, element) -> Optional[str]:
        """Extract best quality image URL from element"""
        try:
            # Try srcset first (usually has highest resolution)
            srcset = element.get_attribute('srcset')
            if srcset:
                urls = []
                for part in srcset.split(','):
                    part = part.strip()
                    if part:
                        url = part.split(' ')[0]
                        urls.append(url)
                if urls:
                    return urls[-1]  # Last is usually highest res
            
            # Fallback to src
            src = element.get_attribute('src')
            if src and 'data:' not in src:
                return src
            
            # Check data-src (lazy loading)
            data_src = element.get_attribute('data-src')
            if data_src and 'data:' not in data_src:
                return data_src
            
            # Check data-srcset
            data_srcset = element.get_attribute('data-srcset')
            if data_srcset:
                urls = []
                for part in data_srcset.split(','):
                    part = part.strip()
                    if part:
                        url = part.split(' ')[0]
                        urls.append(url)
                if urls:
                    return urls[-1]
            
            return None
        except:
            return None
    
    def clean_url(self, url: str) -> str:
        """Remove query parameters from URL"""
        if '?' in url:
            return url.split('?')[0]
        return url
    
    def scrape(self, query: str, max_scrolls: int = 3) -> List[MediaItem]:
        """Override in subclass"""
        raise NotImplementedError


class UnsplashPlaywrightScraper(PlaywrightScraper):
    """Scraper for Unsplash using Playwright with fallback selectors"""
    
    def scrape(self, query: str, max_scrolls: int = 3) -> Tuple[List[MediaItem], str]:
        """
        Returns: (items, selector_used)
        """
        items = []
        selector_used = "none"
        query_encoded = quote_plus(query)
        search_url = f"https://unsplash.com/s/photos/{query_encoded}"
        
        try:
            self.page.goto(search_url, wait_until='networkidle')
            
            # Scroll to load more images
            self.scroll_to_load_content(scrolls=max_scrolls)
            
            # Try multiple selector strategies
            images, selector_used = self.try_selectors('unsplash')
            
            for img in images:
                try:
                    img_url = self.extract_image_url(img)
                    if not img_url:
                        continue
                    
                    img_url = self.clean_url(img_url)
                    
                    # Skip small thumbnails or placeholders
                    if 'thumb' in img_url or 'placeholder' in img_url:
                        continue
                    
                    alt_text = img.get_attribute('alt') or ''
                    
                    item = MediaItem(
                        url=img_url,
                        source="unsplash",
                        media_type="photo",
                        title=alt_text,
                        license="Unsplash License",
                        source_page=search_url,
                        tags=[query]
                    )
                    items.append(item)
                    
                except Exception as e:
                    continue
            
        except PlaywrightTimeout:
            logger.error(f"Timeout loading Unsplash search: {query}")
        except Exception as e:
            logger.error(f"Error scraping Unsplash: {e}")
        
        return items, selector_used


class PexelsPlaywrightScraper(PlaywrightScraper):
    """Scraper for Pexels using Playwright with fallback selectors"""
    
    def scrape(self, query: str, max_scrolls: int = 3) -> Tuple[List[MediaItem], str]:
        items = []
        selector_used = "none"
        query_encoded = query.replace(' ', '%20')
        search_url = f"https://www.pexels.com/search/{query_encoded}/"
        
        try:
            self.page.goto(search_url, wait_until='networkidle')
            
            # Scroll to load more
            self.scroll_to_load_content(scrolls=max_scrolls)
            
            # Try multiple selector strategies
            images, selector_used = self.try_selectors('pexels')
            
            for img in images:
                try:
                    img_url = self.extract_image_url(img)
                    if not img_url:
                        continue
                    
                    img_url = self.clean_url(img_url)
                    
                    alt_text = img.get_attribute('alt') or ''
                    
                    item = MediaItem(
                        url=img_url,
                        source="pexels",
                        media_type="photo",
                        title=alt_text,
                        license="Pexels License",
                        source_page=search_url,
                        tags=[query]
                    )
                    items.append(item)
                    
                except Exception as e:
                    continue
            
        except PlaywrightTimeout:
            logger.error(f"Timeout loading Pexels search: {query}")
        except Exception as e:
            logger.error(f"Error scraping Pexels: {e}")
        
        return items, selector_used


class PixabayPlaywrightScraper(PlaywrightScraper):
    """Scraper for Pixabay using Playwright with fallback selectors"""
    
    def scrape(self, query: str, max_scrolls: int = 2) -> Tuple[List[MediaItem], str]:
        items = []
        selector_used = "none"
        query_encoded = query.replace(' ', '+')
        search_url = f"https://pixabay.com/images/search/{query_encoded}/"
        
        try:
            self.page.goto(search_url, wait_until='networkidle')
            
            # Pixabay may have some lazy loading
            self.scroll_to_load_content(scrolls=max_scrolls)
            
            # Try multiple selector strategies
            images, selector_used = self.try_selectors('pixabay')
            
            for img in images:
                try:
                    img_url = self.extract_image_url(img)
                    if not img_url:
                        continue
                    
                    img_url = self.clean_url(img_url)
                    
                    # Skip tiny thumbnails
                    if '_340' in img_url or '_180' in img_url:
                        # Try to get larger version
                        img_url = img_url.replace('_340', '_1280').replace('_180', '_1280')
                    
                    alt_text = img.get_attribute('alt') or ''
                    
                    item = MediaItem(
                        url=img_url,
                        source="pixabay",
                        media_type="photo",
                        title=alt_text,
                        license="Pixabay License",
                        source_page=search_url,
                        tags=[query]
                    )
                    items.append(item)
                    
                except Exception as e:
                    continue
            
        except PlaywrightTimeout:
            logger.error(f"Timeout loading Pixabay search: {query}")
        except Exception as e:
            logger.error(f"Error scraping Pixabay: {e}")
        
        return items, selector_used


# =============================================================================
# Downloader with Quality Filtering & Deduplication
# =============================================================================

class Downloader:
    """Download and process media files"""
    
    def __init__(self, config: dict, db: DatabaseManager):
        self.config = config
        self.db = db
    
    
    def download_item(self, item: Dict, output_dir: str) -> tuple[bool, str]:
        """Download a single media item. Returns (success, message/filepath)"""
        try:
            # Check if already downloaded
            if item['downloaded']:
                return False, "Already downloaded"
            
            # Determine filename
            url = item['url']
            ext = os.path.splitext(url.split('?')[0])[-1] or '.jpg'
            filename = f"{item['source']}_{item['id']}{ext}"
            
            # Organize by preference
            organize_by = self.config.get('organize_by', 'source')
            if organize_by == 'source':
                subfolder = item['source']
            elif organize_by == 'category':
                labels = json.loads(item.get('auto_labels', '[]'))
                subfolder = labels[0] if labels else 'uncategorized'
            elif organize_by == 'date':
                subfolder = datetime.now().strftime('%Y-%m-%d')
            else:
                subfolder = 'downloads'
            
            save_dir = os.path.join(output_dir, subfolder)
            os.makedirs(save_dir, exist_ok=True)
            
            filepath = os.path.join(save_dir, filename)
            
            # Download with proper headers to avoid 403
            import urllib.request
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
                'Referer': item.get('source_page', ''),
                'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
            }
            req = urllib.request.Request(url, headers=headers)
            
            with urllib.request.urlopen(req, timeout=30) as response:
                with open(filepath, 'wb') as out_file:
                    out_file.write(response.read())
            
            # Calculate perceptual hash for images
            phash = ""
            if filepath.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                try:
                    img = Image.open(filepath)
                    phash = str(imagehash.phash(img))
                    
                    # Check for duplicates
                    dup_url = self.db.phash_exists(phash)
                    if dup_url and dup_url != item['url']:
                        os.remove(filepath)
                        return False, f"Duplicate of {dup_url}"
                except:
                    pass
            
            # Update database
            self.db.update_media(
                item['url'],
                downloaded=True,
                local_path=filepath,
                phash=phash
            )
            
            return True, filepath
            
        except Exception as e:
            return False, str(e)

# =============================================================================
# Optional: Auto-Labeling with CLIP
# =============================================================================

class AutoLabeler:
    """Use CLIP to automatically label images"""
    
    def __init__(self):
        if not HAS_CLIP:
            raise ImportError("CLIP not available")
        
        self.model, _, self.preprocess = open_clip.create_model_and_transforms(
            'ViT-B-32', pretrained='laion2b_s34b_b79k'
        )
        self.tokenizer = open_clip.get_tokenizer('ViT-B-32')
        
        self.categories = [
            'nature', 'landscape', 'portrait', 'people', 'architecture',
            'food', 'animals', 'technology', 'business', 'travel',
            'sports', 'art', 'fashion', 'abstract', 'macro'
        ]
        
        self.model.eval()
    
    def label_image(self, image_path: str, top_k: int = 3) -> List[str]:
        """Return top-k category labels for image"""
        try:
            img = Image.open(image_path).convert('RGB')
            img_tensor = self.preprocess(img).unsqueeze(0)
            
            text = self.tokenizer(self.categories)
            
            with torch.no_grad():
                image_features = self.model.encode_image(img_tensor)
                text_features = self.model.encode_text(text)
                
                image_features /= image_features.norm(dim=-1, keepdim=True)
                text_features /= text_features.norm(dim=-1, keepdim=True)
                
                similarity = (100.0 * image_features @ text_features.T).softmax(dim=-1)
                values, indices = similarity[0].topk(top_k)
            
            labels = [self.categories[idx] for idx in indices]
            return labels
            
        except Exception as e:
            logger.error(f"Error labeling {image_path}: {e}")
            return []


# =============================================================================
# Optional: Quality Evaluation
# =============================================================================

class QualityEvaluator:
    """Evaluate image quality"""
    
    def __init__(self):
        if not HAS_CV2:
            raise ImportError("OpenCV not available")
    
    def evaluate(self, image_path: str) -> Dict[str, float]:
        """Returns quality metrics"""
        try:
            img = cv2.imread(image_path)
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            
            # Sharpness (Laplacian variance)
            sharpness = cv2.Laplacian(gray, cv2.CV_64F).var()
            sharpness_score = min(sharpness / 1000, 1.0)
            
            # Brightness (mean value)
            brightness = gray.mean() / 255.0
            brightness_score = 1.0 - abs(brightness - 0.5) * 2
            
            # Contrast (std deviation)
            contrast = gray.std() / 128.0
            contrast_score = min(contrast, 1.0)
            
            # Overall score
            overall = (sharpness_score * 0.5 + brightness_score * 0.25 + contrast_score * 0.25)
            
            return {
                'sharpness': sharpness_score,
                'brightness': brightness_score,
                'contrast': contrast_score,
                'overall': overall
            }
        except:
            return {'overall': 0.5}


# =============================================================================
# Health Check System
# =============================================================================

def run_health_check(sources: List[str], config: dict) -> List[HealthCheckResult]:
    """
    Run health check on specified sources
    Returns list of HealthCheckResult objects
    """
    results = []
    test_query = "landscape"  # Generic query for testing
    
    scrapers = {
        'unsplash': UnsplashPlaywrightScraper,
        'pexels': PexelsPlaywrightScraper,
        'pixabay': PixabayPlaywrightScraper,
    }
    
    for source in sources:
        if source not in scrapers:
            logger.warning(f"Unknown source: {source}")
            continue
        
        logger.info(f"Health check: {source}")
        start_time = time.time()
        
        try:
            with scrapers[source](config) as scraper:
                items, selector_used = scraper.scrape(test_query, max_scrolls=1)
                duration = time.time() - start_time
                
                expected_min = SOURCES[source]['expected_min']
                results_count = len(items)
                
                # Determine status
                if results_count == 0:
                    status = "CRITICAL"
                elif results_count < expected_min:
                    status = "WARNING"
                else:
                    status = "OK"
                
                result = HealthCheckResult(
                    source=source,
                    query=test_query,
                    results_count=results_count,
                    expected_min=expected_min,
                    test_duration=duration,
                    selector_used=selector_used,
                    status=status
                )
                results.append(result)
                
                logger.info(f"  Status: {status}, Results: {results_count}, Duration: {duration:.1f}s")
        
        except Exception as e:
            duration = time.time() - start_time
            result = HealthCheckResult(
                source=source,
                query=test_query,
                results_count=0,
                expected_min=SOURCES[source]['expected_min'],
                test_duration=duration,
                selector_used="error",
                status="CRITICAL",
                error_message=str(e)
            )
            results.append(result)
            logger.error(f"  Health check failed: {e}")
    
    return results


# =============================================================================
# CLI Interface
# =============================================================================

def cli_scrape(query: str, sources: List[str], scrolls: int, config: dict):
    """CLI scraping function"""
    output_dir = config['output_dir']
    db_path = os.path.join(output_dir, 'media_library.db')
    os.makedirs(output_dir, exist_ok=True)
    
    db = DatabaseManager(db_path)
    
    scrapers = {
        'unsplash': UnsplashPlaywrightScraper,
        'pexels': PexelsPlaywrightScraper,
        'pixabay': PixabayPlaywrightScraper,
    }
    
    total_found = 0
    total_new = 0
    
    print(f"Scraping: {query}")
    print(f"Sources: {', '.join(sources)}")
    print(f"Scrolls per source: {scrolls}")
    print("-" * 40)
    
    for source in sources:
        if source not in scrapers:
            print(f"Unknown source: {source}")
            continue
        
        print(f"\n[{source}] Searching...")
        
        try:
            with scrapers[source](config) as scraper:
                items, selector_used = scraper.scrape(query, max_scrolls=scrolls)
                
                new_count = 0
                for item in items:
                    if not db.url_exists(item.url):
                        db.add_media(item)
                        new_count += 1
                
                print(f"[{source}] Found: {len(items)}, New: {new_count}, Selector: {selector_used}")
                total_found += len(items)
                total_new += new_count
        
        except Exception as e:
            logger.error(f"[{source}] Error: {e}")
            print(f"[{source}] Error: {e}")
    
    print("-" * 40)
    print(f"Total found: {total_found}, New URLs added: {total_new}")
    
    db.close()


def cli_download(batch_size: int, config: dict):
    """CLI download function"""
    output_dir = config['output_dir']
    db_path = os.path.join(output_dir, 'media_library.db')
    
    if not os.path.exists(db_path):
        print(f"Database not found: {db_path}")
        print("Run scrape first.")
        return
    
    db = DatabaseManager(db_path)
    pending = db.get_pending_downloads(limit=batch_size)
    
    if not pending:
        print("No pending downloads.")
        return
    
    print(f"Downloading {len(pending)} items...")
    print("-" * 40)
    
    downloader = Downloader(config, db)
    
    # Optional auto-labeler
    labeler = None
    if config.get('auto_label') and HAS_CLIP:
        print("Loading CLIP for auto-labeling...")
        labeler = AutoLabeler()
    
    # Optional quality evaluator
    evaluator = QualityEvaluator() if HAS_CV2 else None
    
    downloaded = 0
    skipped = 0
    failed = 0
    
    for i, item in enumerate(pending):
        progress = f"[{i+1}/{len(pending)}]"
        
        success, result = downloader.download_item(item, output_dir)
        
        if success:
            downloaded += 1
            filepath = result
            
            # Auto-label
            if labeler and filepath.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                labels = labeler.label_image(filepath)
                if labels:
                    db.update_media(item['url'], auto_labels=labels)
                    print(f"{progress} ✓ Downloaded, labels: {', '.join(labels)}")
                else:
                    print(f"{progress} ✓ Downloaded")
            else:
                print(f"{progress} ✓ Downloaded")
            
            # Quality check
            if evaluator and filepath.lower().endswith(('.jpg', '.jpeg', '.png', '.webp')):
                quality = evaluator.evaluate(filepath)
                db.update_media(item['url'], quality_score=quality['overall'])
                
                if quality['overall'] < config.get('quality_threshold', 0.5):
                    os.remove(filepath)
                    print(f"    → Removed (quality: {quality['overall']:.2f})")
                    skipped += 1
                    downloaded -= 1
        
        elif "Duplicate" in result:
            skipped += 1
            print(f"{progress} ⊘ Duplicate")
        else:
            failed += 1
            print(f"{progress} ✗ Failed: {result[:50]}")
    
    print("-" * 40)
    print(f"Downloaded: {downloaded}, Skipped: {skipped}, Failed: {failed}")
    
    db.close()


def cli_stats(config: dict):
    """Show database stats"""
    output_dir = config['output_dir']
    db_path = os.path.join(output_dir, 'media_library.db')
    
    if not os.path.exists(db_path):
        print(f"Database not found: {db_path}")
        return
    
    db = DatabaseManager(db_path)
    stats = db.get_stats()
    
    print("=" * 40)
    print("Media Library Statistics")
    print("=" * 40)
    print(f"Total URLs:    {stats['total']}")
    print(f"Downloaded:    {stats['downloaded']}")
    print(f"Pending:       {stats['pending']}")
    print()
    
    if stats['by_source']:
        print("By Source:")
        for source, count in sorted(stats['by_source'].items()):
            print(f"  {source:15} {count:>6}")
    print()
    
    if stats['by_type']:
        print("By Type:")
        for mtype, count in sorted(stats['by_type'].items()):
            print(f"  {mtype:15} {count:>6}")
    print()
    
    if stats.get('health_7day'):
        print("Health (Last 7 Days):")
        for key, count in sorted(stats['health_7day'].items()):
            print(f"  {key:25} {count:>6}")
    
    db.close()


def cli_health(sources: List[str], config: dict):
    """Run health check"""
    output_dir = config['output_dir']
    db_path = os.path.join(output_dir, 'media_library.db')
    os.makedirs(output_dir, exist_ok=True)
    
    db = DatabaseManager(db_path)
    
    print("=" * 40)
    print("Scraper Health Check")
    print("=" * 40)
    
    results = run_health_check(sources, config)
    
    critical = []
    warnings = []
    
    for result in results:
        db.add_health_check(result)
        
        if result.status == "CRITICAL":
            critical.append(result)
        elif result.status == "WARNING":
            warnings.append(result)
    
    print()
    print("Summary:")
    print(f"  OK:       {len([r for r in results if r.status == 'OK'])}")
    print(f"  WARNING:  {len(warnings)}")
    print(f"  CRITICAL: {len(critical)}")
    
    if critical:
        print("\n🚨 CRITICAL Issues:")
        for r in critical:
            print(f"  {r.source}: {r.results_count} results (expected {r.expected_min}+)")
            if r.error_message:
                print(f"    Error: {r.error_message}")
    
    if warnings:
        print("\n⚠️ WARNINGS:")
        for r in warnings:
            print(f"  {r.source}: {r.results_count} results (expected {r.expected_min}+)")
    
    db.close()
    
    # Return non-zero exit code if any failures
    return 1 if (critical or warnings) else 0


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Media Scraper - Playwright Edition V2")
    parser.add_argument('command', choices=['scrape', 'download', 'stats', 'health'], 
                       help='Command to run')
    parser.add_argument('--query', '-q', help='Search query (for scrape)')
    parser.add_argument('--sources', '-s', nargs='+', default=['unsplash', 'pexels', 'pixabay'],
                       help='Sources to scrape')
    parser.add_argument('--scrolls', type=int, default=3, help='Scroll iterations per source')
    parser.add_argument('--batch', '-b', type=int, default=50, help='Batch size for download')
    parser.add_argument('--output', '-o', help='Output directory (default: ./MediaLibrary)')
    parser.add_argument('--headless', action='store_true', default=True, help='Run browser headless')
    
    args = parser.parse_args()
    
    config = DEFAULT_CONFIG.copy()
    if args.output:
        config['output_dir'] = args.output
    config['headless'] = args.headless
    
    if args.command == 'scrape':
        if not args.query:
            print("Error: --query required for scrape command")
            sys.exit(1)
        cli_scrape(args.query, args.sources, args.scrolls, config)
    
    elif args.command == 'download':
        cli_download(args.batch, config)
    
    elif args.command == 'stats':
        cli_stats(config)
    
    elif args.command == 'health':
        exit_code = cli_health(args.sources, config)
        sys.exit(exit_code)
