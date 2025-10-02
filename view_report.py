#!/usr/bin/env python3
"""
Interactive UI to view extracted stock data organized by 7 chapters.
Usage: python view_report.py AAPL
"""

import json
import sys
from pathlib import Path


def format_value(data_dict):
    """Format a data field for display."""
    if not isinstance(data_dict, dict):
        return str(data_dict)

    value = data_dict.get('value', 'N/A')
    unit = data_dict.get('unit', '')
    status = data_dict.get('extraction_status', 'unknown')

    # Handle series data (list of dicts)
    if isinstance(value, list) and len(value) > 0:
        if isinstance(value[0], dict):
            # Show first and last entries for series
            if len(value) == 1:
                return f"{value[0]}"
            else:
                return f"{value[0]} ... {value[-1]} ({len(value)} periods)"
        else:
            return f"{value} ({len(value)} items)"

    # Format numeric values
    if isinstance(value, (int, float)):
        if unit == 'percentage':
            return f"{value:.2f}%"
        elif unit == 'USD':
            if abs(value) >= 1_000_000_000:
                return f"${value/1_000_000_000:.2f}B"
            elif abs(value) >= 1_000_000:
                return f"${value/1_000_000:.2f}M"
            else:
                return f"${value:,.2f}"
        elif unit == 'ratio':
            return f"{value:.2f}"
        else:
            return f"{value:,}" if isinstance(value, int) else f"{value:.2f}"

    return str(value)


def print_section(title, data, indent=0):
    """Recursively print a section of data."""
    prefix = "  " * indent
    print(f"\n{prefix}{'='*60}")
    print(f"{prefix}{title}")
    print(f"{prefix}{'='*60}")

    if not data:
        print(f"{prefix}  No data available")
        return

    for key, value in data.items():
        if isinstance(value, dict) and 'value' in value:
            # This is a data field
            status = value.get('extraction_status', 'unknown')
            status_icon = "✅" if status == "extracted" else "❌" if status == "missing" else "⚠️"
            formatted = format_value(value)
            source = value.get('source', 'unknown')

            # Clean up key for display
            display_key = key.replace('_', ' ').title()

            print(f"{prefix}  {status_icon} {display_key}: {formatted}")
            if indent == 0:  # Only show source at top level
                print(f"{prefix}     Source: {source}")
        elif isinstance(value, dict):
            # This is a nested section
            print_section(key.replace('_', ' ').title(), value, indent + 1)
        else:
            # Simple value
            display_key = key.replace('_', ' ').title()
            print(f"{prefix}  {display_key}: {value}")


def load_stock_data(ticker):
    """Load stock data JSON file."""
    data_file = Path(f"extractions/stock_data_{ticker}.json")

    if not data_file.exists():
        print(f"❌ Error: No data file found for {ticker}")
        print(f"   Expected: {data_file}")
        print(f"\n   Run: python extract.py {ticker}")
        sys.exit(1)

    with open(data_file, 'r') as f:
        return json.load(f)


def print_chapter_summary(data):
    """Print summary statistics for each chapter."""
    chapters = {
        'ch1_business': 'Chapter 1: Business Analysis',
        'ch2_management': 'Chapter 2: Management Evaluation',
        'ch3_financials': 'Chapter 3: Financial Analysis',
        'ch4_market_sentiment': 'Chapter 4: Market Sentiment',
        'ch5_ownership': 'Chapter 5: Ownership Structure',
        'ch6_risks': 'Chapter 6: Risk Assessment',
        'ch7_conclusion': 'Chapter 7: Valuation Conclusion'
    }

    print("\n" + "="*80)
    print("CHAPTER COMPLETION SUMMARY")
    print("="*80)

    total_extracted = 0
    total_fields = 0

    for ch_key, ch_name in chapters.items():
        if ch_key not in data:
            print(f"❌ {ch_name}: Not found in data")
            continue

        ch_data = data[ch_key]
        extracted = count_extracted_fields(ch_data)
        total = count_total_fields(ch_data)

        total_extracted += extracted
        total_fields += total

        pct = (extracted / total * 100) if total > 0 else 0
        bar_length = 30
        filled = int(bar_length * pct / 100)
        bar = "█" * filled + "░" * (bar_length - filled)

        print(f"{ch_name}")
        print(f"  [{bar}] {extracted}/{total} ({pct:.0f}%)")

    print("\n" + "="*80)
    overall_pct = (total_extracted / total_fields * 100) if total_fields > 0 else 0
    print(f"OVERALL COMPLETION: {total_extracted}/{total_fields} ({overall_pct:.0f}%)")
    print("="*80)


def count_extracted_fields(obj):
    """Recursively count extracted fields."""
    if not isinstance(obj, dict):
        return 0

    count = 0
    for value in obj.values():
        if isinstance(value, dict):
            if 'extraction_status' in value and value['extraction_status'] == 'extracted':
                count += 1
            else:
                count += count_extracted_fields(value)

    return count


def count_total_fields(obj):
    """Recursively count total fields with extraction_status."""
    if not isinstance(obj, dict):
        return 0

    count = 0
    for value in obj.values():
        if isinstance(value, dict):
            if 'extraction_status' in value:
                count += 1
            else:
                count += count_total_fields(value)

    return count


def view_report(ticker):
    """Main function to display stock report."""
    data = load_stock_data(ticker)

    # Print header
    print("\n" + "="*80)
    print(f"STOCK ANALYSIS REPORT: {ticker}")
    print("="*80)

    # Print metadata
    if 'metadata' in data:
        meta = data['metadata']
        print(f"\nCompany: {meta.get('company_name', 'N/A')}")
        print(f"CIK: {meta.get('cik', 'N/A')}")
        print(f"Extracted: {meta.get('extraction_date', 'N/A')}")
        print(f"Processing Time: {meta.get('processing_time_seconds', 'N/A')}s")

    # Print chapter summary first
    print_chapter_summary(data)

    # Print each chapter in detail
    chapters = [
        ('ch1_business', 'Chapter 1: Business Analysis'),
        ('ch2_management', 'Chapter 2: Management Evaluation'),
        ('ch3_financials', 'Chapter 3: Financial Analysis'),
        ('ch4_market_sentiment', 'Chapter 4: Market Sentiment'),
        ('ch5_ownership', 'Chapter 5: Ownership Structure'),
        ('ch6_risks', 'Chapter 6: Risk Assessment'),
        ('ch7_conclusion', 'Chapter 7: Valuation Conclusion')
    ]

    print("\n\n" + "="*80)
    print("DETAILED DATA BY CHAPTER")
    print("="*80)

    for ch_key, ch_name in chapters:
        if ch_key in data:
            print_section(ch_name, data[ch_key])
        else:
            print(f"\n{'='*60}")
            print(f"{ch_name}")
            print(f"{'='*60}")
            print("  No data available")

    # Print quality gates
    if 'quality_gates' in data:
        print("\n\n" + "="*80)
        print("QUALITY GATES")
        print("="*80)
        for gate, status in data['quality_gates'].items():
            icon = "✅" if status else "❌"
            gate_name = gate.replace('_', ' ').title()
            print(f"{icon} {gate_name}")


if __name__ == '__main__':
    if len(sys.argv) != 2:
        print("Usage: python view_report.py TICKER")
        print("Example: python view_report.py AAPL")
        sys.exit(1)

    ticker = sys.argv[1].upper()
    view_report(ticker)
