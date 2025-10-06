"""
Objective Grading Framework for Investment-Grade Report Quality

This script programmatically analyzes a generated JSON stock report and scores it
based on a rubric of investment-grade criteria.
"""

import json
import sys
from datetime import datetime, timedelta

def grade_completeness(data):
    """Scores the report on how many fields are filled."""
    total_fields = 0
    filled_fields = 0

    def traverse(obj):
        nonlocal total_fields, filled_fields
        if isinstance(obj, dict):
            # Don't count container nodes, only nodes with a 'value' field
            if 'value' in obj:
                total_fields += 1
                if obj['value'] is not None and obj['value'] != []:
                    filled_fields += 1
            else:
                for key, value in obj.items():
                    # Exclude meta-fields from scoring
                    if key not in ['source', 'extraction_status', 'unit', 'reason', 'confidence', 'warning', 'notes', 'interpretation']:
                        traverse(value)
        elif isinstance(obj, list):
            for item in obj:
                traverse(item)

    traverse(data)

    score = (filled_fields / total_fields) * 10 if total_fields > 0 else 0
    return score, f"{filled_fields}/{total_fields} fields filled"

def grade_sourcing(data):
    """Scores the report on verifiability (presence of source and date)."""
    total_valued_nodes = 0
    sourced_nodes = 0
    dated_nodes = 0

    def traverse(obj):
        nonlocal total_valued_nodes, sourced_nodes, dated_nodes
        if isinstance(obj, dict):
            if 'value' in obj and obj['value'] is not None:
                total_valued_nodes += 1
                if obj.get('source'):
                    sourced_nodes += 1
                if obj.get('as_of_date') or obj.get('period_end_date') or obj.get('def14a_filing_date'):
                    dated_nodes += 1

            for key, value in obj.items():
                traverse(value)
        elif isinstance(obj, list):
            for item in obj:
                traverse(item)

    sourcing_score = (sourced_nodes / total_valued_nodes) * 10 if total_valued_nodes > 0 else 0
    dating_score = (dated_nodes / total_valued_nodes) * 10 if total_valued_nodes > 0 else 0

    # Weight sourcing higher than dating for the final score
    final_score = (sourcing_score * 0.6) + (dating_score * 0.4)
    details = f"{sourced_nodes}/{total_valued_nodes} sourced, {dated_nodes}/{total_valued_nodes} dated"
    return final_score, details

def grade_plausibility(data):
    """Scores the report on logical consistency of the data."""
    checks = []
    passed = 0

    # 1. 52-week high > low
    try:
        high = data['ch4_market_sentiment']['52_week_high']['value']
        low = data['ch4_market_sentiment']['52_week_low']['value']
        if high is not None and low is not None:
            checks.append({'name': '52-Week Range', 'passed': high > low, 'details': f'High: {high}, Low: {low}'})
    except KeyError:
        checks.append({'name': '52-Week Range', 'passed': False, 'details': 'Data missing'})

    # 2. Margins are within a reasonable range (-100% to 100%)
    for margin_type in ['gross_margin_current', 'operating_margin_current', 'net_margin_current']:
        try:
            margin = data['ch3_financials'][margin_type]['value']
            if margin is not None:
                checks.append({'name': f'{margin_type} Plausibility', 'passed': -100 <= margin <= 100, 'details': f'Value: {margin}%'})
        except KeyError:
            checks.append({'name': f'{margin_type} Plausibility', 'passed': False, 'details': 'Data missing'})

    # 3. Market cap is positive
    try:
        mc = data['ch1_business']['market_cap']['value']
        if mc is not None:
            checks.append({'name': 'Market Cap > 0', 'passed': float(mc) > 0, 'details': f'Value: {mc}'})
    except (KeyError, ValueError):
        checks.append({'name': 'Market Cap > 0', 'passed': False, 'details': 'Data missing or invalid'})

    passed = sum(c['passed'] for c in checks)
    score = (passed / len(checks)) * 10 if checks else 0
    details = f"{passed}/{len(checks)} checks passed"
    return score, details, [c for c in checks if not c['passed']]

def grade_recency(data):
    """Scores the report on the freshness of its core financial data."""
    try:
        date_str = data['ch3_financials']['revenue_5y_series']['value'][0]['date']
        latest_financial_date = datetime.strptime(date_str, '%Y-%m-%d')

        # Core financials should not be older than ~15 months
        months_old = (datetime.now() - latest_financial_date).days / 30.44

        if months_old <= 15:
            score = 10
        else:
            score = 0

        details = f"Latest financial data is {months_old:.1f} months old"
        return score, details
    except (KeyError, IndexError, TypeError):
        return 0, "No financial data date found"

def grade_report(file_path):
    """
    Main function to grade a JSON report file.
    """
    try:
        with open(file_path, 'r') as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error reading or parsing file: {e}")
        return

    # --- Define Weights ---
    weights = {
        'completeness': 0.30,
        'sourcing': 0.40,
        'plausibility': 0.20,
        'recency': 0.10
    }

    # --- Run Grading Functions ---
    completeness_score, completeness_details = grade_completeness(data)
    sourcing_score, sourcing_details = grade_sourcing(data)
    plausibility_score, plausibility_details, plausibility_failures = grade_plausibility(data)
    recency_score, recency_details = grade_recency(data)

    # --- Calculate Final Score ---
    final_score = (
        completeness_score * weights['completeness'] +
        sourcing_score * weights['sourcing'] +
        plausibility_score * weights['plausibility'] +
        recency_score * weights['recency']
    )

    # --- Print Report ---
    print("="*50)
    print(f"  INVESTMENT-GRADE REPORT CARD: {data.get('meta', {}).get('ticker', 'N/A')}")
    print("="*50)
    print(f"\nFINAL SCORE: {final_score:.2f} / 10.0")
    print("-" * 50)

    print(f"\n1. Completeness: {completeness_score:.2f}/10 ({completeness_details})")
    print(f"2. Sourcing & Verifiability: {sourcing_score:.2f}/10 ({sourcing_details})")
    print(f"3. Plausibility: {plausibility_score:.2f}/10 ({plausibility_details})")
    if plausibility_failures:
        print("   - Failures:")
        for fail in plausibility_failures:
            print(f"     - {fail['name']}: {fail['details']}")
    print(f"4. Recency: {recency_score:.2f}/10 ({recency_details})")

    print("\n" + "-"*50)
    print("RECOMMENDATIONS:")
    if final_score < 7:
        print("- Major improvements needed across the board.")
    elif final_score < 9:
        print("- Good foundation, but focus on improving sourcing and fixing plausibility issues.")
    else:
        print("- Excellent quality. Minor tweaks may improve the score further.")

if __name__ == '__main__':
    if len(sys.argv) != 2:
        print("Usage: python grade_report.py <path_to_report.json>")
        sys.exit(1)

    grade_report(sys.argv[1])