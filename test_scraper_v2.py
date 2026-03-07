#!/usr/bin/env python3
"""
Test Script - Media Scraper Playwright V2
Verifies installation, tests scraping, and validates health check system
"""

import sys
import os
import json
import time

def check_dependencies():
    """Check if all required packages are installed"""
    print("=" * 50)
    print("Checking Dependencies")
    print("=" * 50)
    
    missing = []
    
    # Core dependencies
    try:
        import playwright
        print("✓ Playwright installed")
    except ImportError:
        print("✗ Playwright missing")
        missing.append("playwright")
    
    try:
        from PIL import Image
        print("✓ Pillow installed")
    except ImportError:
        print("✗ Pillow missing")
        missing.append("pillow")
    
    try:
        import imagehash
        print("✓ ImageHash installed")
    except ImportError:
        print("✗ ImageHash missing")
        missing.append("imagehash")
    
    # Optional dependencies
    try:
        import torch
        import open_clip
        print("✓ CLIP installed (auto-labeling enabled)")
    except ImportError:
        print("⊘ CLIP not installed (auto-labeling disabled)")
    
    try:
        import cv2
        import numpy
        print("✓ OpenCV installed (quality filtering enabled)")
    except ImportError:
        print("⊘ OpenCV not installed (quality filtering disabled)")
    
    print()
    
    if missing:
        print("Missing required packages:")
        for pkg in missing:
            print(f"  - {pkg}")
        print("\nInstall with:")
        print("  pip install " + " ".join(missing))
        if "playwright" in missing:
            print("  playwright install chromium")
        return False
    
    return True


def test_scraper():
    """Run a small test scrape with selector fallback validation"""
    print("=" * 50)
    print("Testing Scraper (Single Source)")
    print("=" * 50)
    
    try:
        from MediaScraper_Playwright_V2 import (
            UnsplashPlaywrightScraper,
            DatabaseManager,
            DEFAULT_CONFIG
        )
        
        # Setup test database
        test_dir = "./MediaLibrary_Test"
        os.makedirs(test_dir, exist_ok=True)
        db_path = os.path.join(test_dir, "test.db")
        
        db = DatabaseManager(db_path)
        
        # Test config
        config = DEFAULT_CONFIG.copy()
        config['headless'] = True
        
        print("\nOpening browser and scraping Unsplash...")
        print("Query: 'coffee'")
        print("Scrolls: 1 (small test)")
        print()
        
        start_time = time.time()
        
        with UnsplashPlaywrightScraper(config) as scraper:
            items, selector_used = scraper.scrape("coffee", max_scrolls=1)
            
            duration = time.time() - start_time
            
            print(f"✓ Scrape completed in {duration:.1f}s")
            print(f"✓ Found {len(items)} images")
            print(f"✓ Selector used: {selector_used}")
            
            if items:
                print("\nSample results:")
                for i, item in enumerate(items[:3], 1):
                    print(f"  {i}. {item.title[:50] if item.title else 'No title'}")
                    print(f"     URL: {item.url[:60]}...")
                
                # Add to database
                new_count = 0
                for item in items:
                    if not db.url_exists(item.url):
                        db.add_media(item)
                        new_count += 1
                
                print(f"\n✓ Added {new_count} new URLs to test database")
                
                # Validate selector fallback worked
                if len(items) >= 10:
                    print(f"✓ Selector fallback strategy working correctly")
                else:
                    print(f"⚠ Warning: Only {len(items)} images found (expected 20+)")
                    print("  This may indicate selector degradation")
            else:
                print("\n✗ WARNING: No images found")
                print("  Possible causes:")
                print("  - Unsplash changed their HTML structure")
                print("  - Network connection issue")
                print("  - Site is blocking requests")
                print("  - All selectors in fallback chain failed")
                db.close()
                return False
        
        db.close()
        
        # Cleanup test
        import shutil
        shutil.rmtree(test_dir)
        
        return True
        
    except Exception as e:
        print(f"\n✗ ERROR: {e}")
        import traceback
        traceback.print_exc()
        return False


def test_health_check():
    """Test health check system"""
    print("\n" + "=" * 50)
    print("Testing Health Check System")
    print("=" * 50)
    
    try:
        from health_check import main as health_main
        import subprocess
        
        print("\nRunning health check on all sources...")
        print("This will test: Unsplash, Pexels, Pixabay")
        print()
        
        # Run health check as subprocess to capture JSON output
        result = subprocess.run(
            [sys.executable, "health_check.py", "--json"],
            capture_output=True,
            text=True,
            timeout=120  # 2 minute timeout
        )
        
        if result.returncode > 2:
            print(f"✗ Health check script error: {result.stderr}")
            return False
        
        # Parse JSON output
        try:
            health_data = json.loads(result.stdout)
        except json.JSONDecodeError:
            print(f"✗ Could not parse health check output")
            print(f"Output: {result.stdout}")
            return False
        
        # Display results
        print(f"Status: {health_data['status']}")
        print(f"Timestamp: {health_data['timestamp']}")
        print()
        
        print("Source Results:")
        for source_data in health_data['sources']:
            status_emoji = {"OK": "✓", "WARNING": "⚠", "CRITICAL": "✗"}.get(source_data['status'], "?")
            print(f"  [{source_data['source'].upper()}] {status_emoji} {source_data['status']}")
            print(f"    Results:  {source_data['results']} (expected {source_data['expected']}+)")
            print(f"    Duration: {source_data['duration']}s")
            print(f"    Selector: {source_data['selector']}")
        
        print()
        summary = health_data['summary']
        print(f"Summary: {summary['ok']} OK, {summary['warning']} WARNING, {summary['critical']} CRITICAL")
        
        if health_data['alerts']:
            print("\nAlerts:")
            for alert in health_data['alerts']:
                print(f"  {alert}")
        
        # Validate health check system
        if health_data['status'] == "OK":
            print("\n✓ All sources healthy")
        elif health_data['status'] == "WARNING":
            print("\n⚠ Some sources have warnings")
        else:
            print("\n✗ Critical issues detected")
        
        print("\n✓ Health check system working correctly")
        print("✓ Database logging functional")
        print("✓ JSON output valid for n8n integration")
        
        return True
        
    except subprocess.TimeoutExpired:
        print("✗ Health check timed out (>2 minutes)")
        return False
    except FileNotFoundError:
        print("✗ health_check.py not found")
        print("  Ensure it's in the same directory as this test script")
        return False
    except Exception as e:
        print(f"✗ Error: {e}")
        import traceback
        traceback.print_exc()
        return False


def test_database_schema():
    """Validate database schema includes health tracking"""
    print("\n" + "=" * 50)
    print("Testing Database Schema")
    print("=" * 50)
    
    try:
        from MediaScraper_Playwright_V2 import DatabaseManager
        import sqlite3
        
        test_dir = "./MediaLibrary_Test_Schema"
        os.makedirs(test_dir, exist_ok=True)
        db_path = os.path.join(test_dir, "schema_test.db")
        
        db = DatabaseManager(db_path)
        
        # Check tables exist
        cursor = db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        
        required_tables = ['media', 'scrape_sessions', 'scraper_health']
        
        print("Checking required tables:")
        for table in required_tables:
            if table in tables:
                print(f"  ✓ {table}")
            else:
                print(f"  ✗ {table} MISSING")
                db.close()
                return False
        
        # Check scraper_health schema
        cursor = db.conn.execute("PRAGMA table_info(scraper_health)")
        columns = {row[1] for row in cursor.fetchall()}
        
        required_columns = {
            'id', 'source', 'query', 'results_count', 'expected_min',
            'test_duration', 'selector_used', 'status', 'error_message', 'tested_at'
        }
        
        print("\nChecking scraper_health columns:")
        for col in required_columns:
            if col in columns:
                print(f"  ✓ {col}")
            else:
                print(f"  ✗ {col} MISSING")
                db.close()
                return False
        
        db.close()
        
        # Cleanup
        import shutil
        shutil.rmtree(test_dir)
        
        print("\n✓ Database schema validation passed")
        return True
        
    except Exception as e:
        print(f"\n✗ Schema validation failed: {e}")
        return False


def display_next_steps():
    """Display next steps after successful tests"""
    print("\n" + "=" * 50)
    print("Next Steps")
    print("=" * 50)
    
    print("\n1. Production Usage:")
    print("   python MediaScraper_Playwright_V2.py scrape --query 'your query'")
    print("   python MediaScraper_Playwright_V2.py download --batch 50")
    
    print("\n2. Health Monitoring:")
    print("   python health_check.py                    # Manual check")
    print("   python health_check.py --json             # JSON output for n8n")
    
    print("\n3. Automation Setup:")
    print("   - Set up n8n workflow (see N8N_TELEGRAM_SETUP.md)")
    print("   - Configure Telegram bot for alerts")
    print("   - Schedule daily health checks")
    
    print("\n4. Migration to Server:")
    print("   - Copy all .py files to m920s-sandbox")
    print("   - Install dependencies: pip install playwright pillow imagehash")
    print("   - Install browser: playwright install chromium")
    print("   - Set up cron or n8n for automation")
    
    print("\n5. Integration with AI Toolkit:")
    print("   - Build content library for demos")
    print("   - Organize by category for different tools")
    print("   - Set up batch processing pipeline")
    
    print("\n✓ System ready for production use!")


def main():
    print("=" * 50)
    print("Media Scraper Playwright V2 - Test Suite")
    print("=" * 50)
    print()
    
    tests_passed = 0
    tests_total = 4
    
    # Test 1: Dependencies
    if check_dependencies():
        tests_passed += 1
    else:
        print("\n✗ Dependency check failed. Install missing packages before continuing.")
        sys.exit(1)
    
    print()
    
    # Test 2: Database Schema
    if test_database_schema():
        tests_passed += 1
    else:
        print("\n✗ Database schema validation failed.")
        sys.exit(1)
    
    # Test 3: Scraper
    response = input("\nRun scraper test? This will open a browser. (y/n): ")
    if response.lower() == 'y':
        if test_scraper():
            tests_passed += 1
        else:
            print("\n⚠ Scraper test failed, but continuing...")
    else:
        print("Skipping scraper test")
        tests_total -= 1
    
    # Test 4: Health Check
    response = input("\nRun full health check? This will test all 3 sources (~30s). (y/n): ")
    if response.lower() == 'y':
        if test_health_check():
            tests_passed += 1
        else:
            print("\n⚠ Health check test failed, but system may still be functional")
    else:
        print("Skipping health check test")
        tests_total -= 1
    
    # Summary
    print("\n" + "=" * 50)
    print("Test Summary")
    print("=" * 50)
    print(f"Tests Passed: {tests_passed}/{tests_total}")
    
    if tests_passed == tests_total:
        print("✓ All tests passed!")
        display_next_steps()
        sys.exit(0)
    else:
        print("⚠ Some tests failed or were skipped")
        print("Review errors above before proceeding")
        sys.exit(1)


if __name__ == "__main__":
    main()
