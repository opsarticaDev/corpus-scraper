#!/usr/bin/env python3
"""
Health Check Script for Media Scraper
Designed for integration with n8n workflows and Telegram alerts

USAGE:
    # Run health check on all sources
    python health_check.py
    
    # Run health check on specific sources
    python health_check.py --sources unsplash pexels
    
    # Output JSON for n8n integration
    python health_check.py --json
    
    # Quiet mode (only output if issues found)
    python health_check.py --quiet

EXIT CODES:
    0 = All sources OK
    1 = Warnings detected
    2 = Critical failures detected

OUTPUT FORMAT (--json):
    {
        "status": "CRITICAL|WARNING|OK",
        "timestamp": "2026-02-01T12:00:00",
        "sources": [
            {
                "source": "unsplash",
                "status": "OK",
                "results": 65,
                "expected": 20,
                "duration": 8.3,
                "selector": "img[srcset]"
            }
        ],
        "summary": {
            "ok": 2,
            "warning": 0,
            "critical": 1
        },
        "alerts": [
            "🚨 CRITICAL: Pixabay returned 0 results (expected 15+)"
        ]
    }
"""

import sys
import os
import json
import argparse
from datetime import datetime
from pathlib import Path

# Add current directory to path to import MediaScraper
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from MediaScraper_Playwright_V2 import (
        run_health_check,
        DatabaseManager,
        DEFAULT_CONFIG,
        SOURCES
    )
except ImportError:
    print("ERROR: Cannot import MediaScraper_Playwright_V2.py")
    print("Ensure health_check.py is in the same directory as MediaScraper_Playwright_V2.py")
    sys.exit(1)


def generate_alerts(results):
    """Generate human-readable alert messages"""
    alerts = []
    
    for result in results:
        if result.status == "CRITICAL":
            alerts.append(
                f"🚨 CRITICAL: {result.source.capitalize()} returned {result.results_count} results "
                f"(expected {result.expected_min}+)"
            )
            if result.error_message:
                alerts.append(f"   Error: {result.error_message}")
        
        elif result.status == "WARNING":
            alerts.append(
                f"⚠️ WARNING: {result.source.capitalize()} returned {result.results_count} results "
                f"(expected {result.expected_min}+)"
            )
    
    return alerts


def format_json_output(results):
    """Format results as JSON for n8n integration"""
    # Determine overall status
    statuses = [r.status for r in results]
    if "CRITICAL" in statuses:
        overall_status = "CRITICAL"
    elif "WARNING" in statuses:
        overall_status = "WARNING"
    else:
        overall_status = "OK"
    
    # Build source details
    sources = []
    for result in results:
        sources.append({
            "source": result.source,
            "status": result.status,
            "results": result.results_count,
            "expected": result.expected_min,
            "duration": round(result.test_duration, 2),
            "selector": result.selector_used,
            "error": result.error_message if result.error_message else None
        })
    
    # Summary counts
    summary = {
        "ok": len([r for r in results if r.status == "OK"]),
        "warning": len([r for r in results if r.status == "WARNING"]),
        "critical": len([r for r in results if r.status == "CRITICAL"])
    }
    
    # Generate alerts
    alerts = generate_alerts(results)
    
    output = {
        "status": overall_status,
        "timestamp": datetime.now().isoformat(),
        "sources": sources,
        "summary": summary,
        "alerts": alerts
    }
    
    return json.dumps(output, indent=2)


def format_human_output(results, verbose=True):
    """Format results for human reading"""
    lines = []
    
    lines.append("=" * 50)
    lines.append("Media Scraper Health Check")
    lines.append(f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("=" * 50)
    
    for result in results:
        status_emoji = {
            "OK": "✓",
            "WARNING": "⚠️",
            "CRITICAL": "✗"
        }.get(result.status, "?")
        
        lines.append(f"\n[{result.source.upper()}] {status_emoji} {result.status}")
        lines.append(f"  Results:  {result.results_count} (expected {result.expected_min}+)")
        lines.append(f"  Duration: {result.test_duration:.1f}s")
        lines.append(f"  Selector: {result.selector_used}")
        
        if result.error_message:
            lines.append(f"  Error:    {result.error_message}")
    
    lines.append("\n" + "=" * 50)
    lines.append("Summary")
    lines.append("=" * 50)
    
    ok_count = len([r for r in results if r.status == "OK"])
    warning_count = len([r for r in results if r.status == "WARNING"])
    critical_count = len([r for r in results if r.status == "CRITICAL"])
    
    lines.append(f"OK:       {ok_count}")
    lines.append(f"WARNING:  {warning_count}")
    lines.append(f"CRITICAL: {critical_count}")
    
    # Add alerts
    alerts = generate_alerts(results)
    if alerts:
        lines.append("\n" + "=" * 50)
        lines.append("Alerts")
        lines.append("=" * 50)
        for alert in alerts:
            lines.append(alert)
    
    return "\n".join(lines)


def save_to_database(results, db_path):
    """Save health check results to database"""
    try:
        db = DatabaseManager(db_path)
        for result in results:
            db.add_health_check(result)
        db.close()
        return True
    except Exception as e:
        print(f"Warning: Could not save to database: {e}", file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser(
        description="Health check for Media Scraper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Standard health check
  python health_check.py
  
  # JSON output for n8n
  python health_check.py --json
  
  # Quiet mode (only show issues)
  python health_check.py --quiet
  
  # Check specific sources
  python health_check.py --sources unsplash pexels
        """
    )
    
    parser.add_argument('--sources', '-s', nargs='+', 
                       default=['unsplash', 'pexels', 'pixabay'],
                       help='Sources to check')
    parser.add_argument('--json', action='store_true',
                       help='Output JSON format for n8n integration')
    parser.add_argument('--quiet', '-q', action='store_true',
                       help='Only output if issues found')
    parser.add_argument('--output', '-o',
                       help='Output directory (default: ./MediaLibrary)')
    parser.add_argument('--no-save', action='store_true',
                       help='Do not save results to database')
    parser.add_argument('--headless', action='store_true', default=True,
                       help='Run browser in headless mode')
    
    args = parser.parse_args()
    
    # Setup config
    config = DEFAULT_CONFIG.copy()
    if args.output:
        config['output_dir'] = args.output
    config['headless'] = args.headless
    
    # Run health check
    try:
        results = run_health_check(args.sources, config)
    except Exception as e:
        if args.json:
            error_output = {
                "status": "ERROR",
                "timestamp": datetime.now().isoformat(),
                "error": str(e),
                "sources": [],
                "summary": {"ok": 0, "warning": 0, "critical": 0},
                "alerts": [f"❌ Health check failed: {str(e)}"]
            }
            print(json.dumps(error_output, indent=2))
        else:
            print(f"ERROR: Health check failed: {e}", file=sys.stderr)
        sys.exit(2)
    
    # Save to database (unless disabled)
    if not args.no_save:
        db_path = os.path.join(config['output_dir'], 'media_library.db')
        save_to_database(results, db_path)
    
    # Determine exit code
    statuses = [r.status for r in results]
    if "CRITICAL" in statuses:
        exit_code = 2
    elif "WARNING" in statuses:
        exit_code = 1
    else:
        exit_code = 0
    
    # Output results
    if args.json:
        print(format_json_output(results))
    else:
        # Quiet mode: only output if there are issues
        if args.quiet and exit_code == 0:
            pass  # No output
        else:
            print(format_human_output(results))
    
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
