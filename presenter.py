#!/usr/bin/env python3
"""
Generates a 7-chapter PDF stock analysis report from extracted JSON data.
Usage: python presenter.py <TICKER>
"""

import json
import sys
import os
from pathlib import Path
from fpdf import FPDF
from fpdf.enums import XPos, YPos
from datetime import datetime
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker

# --- Constants ---
A4_WIDTH = 210
MARGIN = 15
USABLE_WIDTH = A4_WIDTH - 2 * MARGIN

# --- PDF Class with Header/Footer ---
class PDF(FPDF):
    def __init__(self, ticker, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ticker = ticker

    def header(self):
        self.set_font('Helvetica', 'I', 8)
        self.cell(0, 10, f'Stock Analysis Report: {self.ticker}', new_x=XPos.RIGHT, new_y=YPos.TOP, align='L')
        self.cell(0, 10, datetime.now().strftime("%Y-%m-%d"), new_x=XPos.RIGHT, new_y=YPos.TOP, align='R')
        self.ln(15)

    def footer(self):
        self.set_y(-15)
        self.set_font('Helvetica', 'I', 8)
        self.cell(0, 10, f'Page {self.page_no()}', new_x=XPos.RIGHT, new_y=YPos.TOP, align='C')

    def chapter_title(self, num, title):
        self.add_page()
        self.set_font('Helvetica', 'B', 24)
        self.set_fill_color(240, 240, 240)
        self.cell(0, 20, f"Chapter {num}: {title}", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='L', fill=True)
        self.ln(10)

    def section_title(self, title):
        self.set_font('Helvetica', 'B', 16)
        self.ln(8)
        self.cell(0, 8, title, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='L')
        self.ln(4)

    def body_text(self, text):
        self.set_font('Helvetica', '', 11)
        self.multi_cell(USABLE_WIDTH, 5, str(text))
        self.ln(4)

    def key_value_table(self, data, table_width=USABLE_WIDTH):
        self.set_font('Helvetica', '', 10)
        col_width = table_width / 2
        line_height = self.font_size * 1.5

        for key, value in data.items():
            # Key cell
            self.set_font('Helvetica', 'B', 10)
            self.cell(col_width, line_height, key, border=1)
            # Value cell
            self.set_font('Helvetica', '', 10)
            self.multi_cell(col_width, line_height, value, border=1, new_x=XPos.LMARGIN, new_y=YPos.NEXT)

class Presenter:
    """
    Handles the creation of the PDF report from stock data.
    """
    def __init__(self, ticker):
        self.ticker = ticker
        self.data = self._load_stock_data()
        self.pdf = PDF(self.ticker)
        self.pdf.set_auto_page_break(auto=True, margin=MARGIN)
        self.pdf.set_margins(MARGIN, MARGIN, MARGIN)
        self.temp_files = []


    def _load_stock_data(self):
        """Load stock data JSON file."""
        data_file = Path(f"extractions/stock_data_{self.ticker}.json")
        if not data_file.exists():
            print(f"❌ Error: No data file found for {self.ticker}")
            sys.exit(1)

        print(f"📄 Loading data from {data_file}...")
        with open(data_file, 'r') as f:
            return json.load(f)

    def _get_data(self, path, default="N/A"):
        """Safely get nested data from the loaded JSON."""
        keys = path.split('.')
        val = self.data
        for key in keys:
            if isinstance(val, dict) and key in val:
                val = val[key]
            else:
                return default
        return val

    def _format_value(self, data_obj=None, path=None):
        """Format a data field for display. Provide either data_obj or path."""
        if path:
            data_dict = self._get_data(path)
        else:
            data_dict = data_obj

        if not isinstance(data_dict, dict):
            return str(data_dict) if data_dict is not None else "N/A"

        value = data_dict.get('value')
        if value is None:
            return "N/A"

        unit = data_dict.get('unit', '')

        if isinstance(value, list) and len(value) > 0:
            if isinstance(value[0], dict) and 'date' in value[0] and 'value' in value[0]:
                 return f"{len(value)} periods, from {value[0]['date']} to {value[-1]['date']}"
            return f"{len(value)} periods of data"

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

    def _create_revenue_chart(self):
        """Generates a bar chart for the 5-year revenue trend."""
        revenue_series = self._get_data('ch3_financials.income_statement.revenue_5y_series.value')

        if not isinstance(revenue_series, list) or len(revenue_series) < 2:
            return None

        years = [item['date'] for item in revenue_series]
        revenues = [item['value'] / 1_000_000_000 for item in revenue_series] # In billions

        plt.style.use('seaborn-v0_8-whitegrid')
        fig, ax = plt.subplots(figsize=(8, 4))
        bars = ax.bar(years, revenues, color='#4A90E2')

        ax.set_title(f'{self.ticker} 5-Year Revenue Trend', fontsize=14, weight='bold')
        ax.set_ylabel('Revenue (in Billions USD)', fontsize=10)
        ax.set_xlabel('Fiscal Year', fontsize=10)
        ax.grid(axis='y', linestyle='--', alpha=0.7)
        ax.yaxis.set_major_formatter(mticker.FormatStrFormatter('$%.1fB'))
        plt.xticks(rotation=45, ha='right')

        # Add data labels on top of bars
        for bar in bars:
            yval = bar.get_height()
            ax.text(bar.get_x() + bar.get_width()/2.0, yval, f'${yval:.1f}B', va='bottom', ha='center')

        plt.tight_layout()

        chart_path = Path(f"reports/temp_revenue_chart_{self.ticker}.png")
        plt.savefig(chart_path, dpi=300)
        plt.close()

        self.temp_files.append(chart_path)
        return chart_path

    def generate_report(self):
        print("🚀 Starting PDF report generation...")
        self._add_cover_page()
        self._add_executive_summary()
        self._add_chapter_1()
        self._add_chapter_2()
        self._add_chapter_3()
        self._add_chapter_4()
        self._add_chapter_5()
        self._add_chapter_6()
        self._add_chapter_7()
        self._add_appendices()
        self._save_pdf()

    def _add_cover_page(self):
        self.pdf.add_page()
        self.pdf.set_y(60)
        self.pdf.set_font('Helvetica', 'B', 36)
        self.pdf.cell(0, 20, "Stock Analysis Report", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')
        self.pdf.set_font('Helvetica', 'B', 48)
        self.pdf.cell(0, 40, self.ticker, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')

        company_name = self._get_data('metadata.company_name')
        self.pdf.set_font('Helvetica', '', 20)
        self.pdf.cell(0, 15, company_name, new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')

        self.pdf.set_y(-50)
        self.pdf.set_font('Helvetica', 'I', 12)
        self.pdf.cell(0, 10, f"Report Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')
        self.pdf.cell(0, 10, "Generated by Deep Research Stock Analysis Tool", new_x=XPos.LMARGIN, new_y=YPos.NEXT, align='C')

    def _add_executive_summary(self):
        self.pdf.chapter_title("ES", "Executive Summary")

        self.pdf.section_title("Company Snapshot")
        snapshot_data = {
            "Company Name": self._get_data('metadata.company_name'),
            "Ticker Symbol": self._get_data('metadata.ticker'),
            "Exchange": self._format_value(path='ch1_business.company_profile.exchange'),
            "Sector": self._format_value(path='ch1_business.company_profile.sector'),
            "Industry": self._format_value(path='ch1_business.company_profile.industry'),
            "Analysis Date": datetime.now().strftime("%Y-%m-%d")
        }
        self.pdf.key_value_table(snapshot_data)

        self.pdf.section_title("Key Metrics Dashboard")
        metrics_data = {
            "Market Cap": self._format_value(path='ch3_financials.valuation.market_cap'),
            "Enterprise Value": self._format_value(path='ch3_financials.valuation.enterprise_value'),
            "Revenue (TTM)": self._format_value(path='ch3_financials.income_statement.revenue_ttm'),
            "Gross Margin": self._format_value(path='ch3_financials.income_statement.gross_margin'),
            "Operating Margin": self._format_value(path='ch3_financials.income_statement.operating_margin'),
            "Net Margin": self._format_value(path='ch3_financials.income_statement.net_margin'),
            "P/E Ratio": self._format_value(path='ch3_financials.valuation.pe_ratio'),
            "Debt/Equity": self._format_value(path='ch3_financials.balance_sheet.debt_to_equity_ratio'),
        }
        self.pdf.key_value_table(metrics_data)

    def _add_chapter_1(self):
        self.pdf.chapter_title(1, "Business Analysis")

        self.pdf.section_title("1.1 Core Business Understanding")
        self.pdf.body_text(self._format_value(path='ch1_business.company_profile.business_description'))

        self.pdf.section_title("1.2 Industry Analysis")
        industry_data = {
            "Sector": self._format_value(path='ch1_business.company_profile.sector'),
            "Industry": self._format_value(path='ch1_business.company_profile.industry'),
        }
        self.pdf.key_value_table(industry_data)

    def _add_chapter_2(self):
        self.pdf.chapter_title(2, "Management Evaluation")
        self.pdf.section_title("2.1 Leadership Assessment")

        management_data = {
            "CEO": self._format_value(path='ch2_management.leadership.ceo'),
            "CFO": self._format_value(path='ch2_management.leadership.cfo'),
        }
        self.pdf.key_value_table(management_data)

    def _add_chapter_3(self):
        self.pdf.chapter_title(3, "Financial Analysis")

        self.pdf.section_title("3.1 Revenue Analysis")
        chart_path = self._create_revenue_chart()
        if chart_path:
            self.pdf.image(chart_path, w=USABLE_WIDTH)
            self.pdf.ln(5)
        else:
            self.pdf.body_text("Revenue trend chart could not be generated (insufficient data).")

        self.pdf.section_title("3.2 Profitability Analysis")
        profit_data = {
            "Gross Margin": self._format_value(path='ch3_financials.income_statement.gross_margin'),
            "Operating Margin": self._format_value(path='ch3_financials.income_statement.operating_margin'),
            "Net Margin": self._format_value(path='ch3_financials.income_statement.net_margin'),
        }
        self.pdf.key_value_table(profit_data)

        self.pdf.section_title("3.5 Balance Sheet Strength")
        balance_sheet_data = {
            "Total Debt": self._format_value(path='ch3_financials.balance_sheet.total_debt'),
            "Total Liquidity": self._format_value(path='ch3_financials.balance_sheet.total_liquidity'),
            "Debt/Equity Ratio": self._format_value(path='ch3_financials.balance_sheet.debt_to_equity_ratio'),
            "Current Ratio": self._format_value(path='ch3_financials.balance_sheet.current_ratio'),
        }
        self.pdf.key_value_table(balance_sheet_data)

        self.pdf.section_title("3.6 Valuation Metrics")
        valuation_data = {
            "P/E Ratio": self._format_value(path='ch3_financials.valuation.pe_ratio'),
            "P/S Ratio": self._format_value(path='ch3_financials.valuation.ps_ratio'),
            "P/B Ratio": self._format_value(path='ch3_financials.valuation.pb_ratio'),
            "EV/Revenue": self._format_value(path='ch3_financials.valuation.ev_to_revenue'),
            "EV/EBITDA": self._format_value(path='ch3_financials.valuation.ev_to_ebitda'),
        }
        self.pdf.key_value_table(valuation_data)

    def _add_chapter_4(self):
        self.pdf.chapter_title(4, "Market Sentiment")

        self.pdf.section_title("4.1 Current Market Perception")
        market_perception_data = {
            "Current Price": self._format_value(path='ch4_market_sentiment.current_price'),
            "52-Week High": self._format_value(path='ch4_market_sentiment.fifty_two_week_high'),
            "52-Week Low": self._format_value(path='ch4_market_sentiment.fifty_two_week_low'),
            "50-Day Moving Average": self._format_value(path='ch4_market_sentiment.fifty_day_ma'),
            "200-Day Moving Average": self._format_value(path='ch4_market_sentiment.two_hundred_day_ma'),
        }
        self.pdf.key_value_table(market_perception_data)

        self.pdf.section_title("4.2 Analyst Coverage")
        analyst_data = {
            "Analyst Target Price": self._format_value(path='ch4_market_sentiment.analyst_ratings.target_price'),
            "Consensus Rating": f"{self._get_data('ch4_market_sentiment.analyst_ratings.rating_distribution.buy', 0)} Buy, {self._get_data('ch4_market_sentiment.analyst_ratings.rating_distribution.hold', 0)} Hold, {self._get_data('ch4_market_sentiment.analyst_ratings.rating_distribution.sell', 0)} Sell",
        }
        self.pdf.key_value_table(analyst_data)

    def _add_chapter_5(self):
        self.pdf.chapter_title(5, "Ownership Structure")
        self.pdf.section_title("5.1 Institutional Ownership")
        ownership_data = {
            "Institutional Ownership": self._format_value(path='ch5_ownership.institutional_ownership_percentage'),
            "Insider Ownership": self._format_value(path='ch5_ownership.insider_ownership_percentage'),
        }
        self.pdf.key_value_table(ownership_data)

    def _add_chapter_6(self):
        self.pdf.chapter_title(6, "Risk Assessment")
        self.pdf.section_title("6.1 Risk Factors (from 10-K)")

        risks = self._get_data('ch6_risks.risk_factors')
        if isinstance(risks, list) and risks:
            for i, risk in enumerate(risks[:5]): # Show top 5 risks
                self.pdf.body_text(f"{i+1}. {risk.get('risk', 'N/A')}")
        else:
            self.pdf.body_text("No risk factors were extracted.")

    def _add_chapter_7(self):
        self.pdf.chapter_title(7, "Valuation Conclusion")
        self.pdf.section_title("7.1 Synthesis of Findings")
        self.pdf.body_text(self._format_value(path='ch7_conclusion.investment_thesis'))

    def _add_appendices(self):
        self.pdf.chapter_title("A", "Appendices")
        self.pdf.section_title("Data Sources")
        self.pdf.body_text("Primary data sourced from SEC EDGAR filings (10-K, 10-Q) and AlphaVantage for market data.")

        self.pdf.section_title("Disclaimer")
        self.pdf.body_text("This report is for educational purposes only and does not constitute investment advice. All financial data is subject to change and may contain inaccuracies. Consult a licensed financial advisor before making any investment decisions.")

    def _save_pdf(self):
        output_dir = Path("reports")
        output_dir.mkdir(exist_ok=True)
        output_path = output_dir / f"stock_report_{self.ticker}.pdf"

        try:
            self.pdf.output(output_path)
            print(f"✅ Successfully generated report: {output_path}")
        finally:
            # Clean up temporary files
            for temp_file in self.temp_files:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
                    print(f"🗑️ Removed temporary file: {temp_file}")


def main():
    if len(sys.argv) != 2:
        print("Usage: python presenter.py <TICKER>")
        sys.exit(1)

    ticker = sys.argv[1].upper()
    presenter = Presenter(ticker)
    presenter.generate_report()

if __name__ == "__main__":
    main()