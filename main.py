#!/usr/bin/env python3
"""
HMRC Monthly FX Rate Downloader
Downloads, validates, and combines monthly exchange rate CSVs from HMRC.
"""

import argparse
import logging
import sys
import os
import re
import datetime
from urllib.parse import urljoin
from typing import List, Dict, Optional

import requests
import yaml
import pandas as pd
from bs4 import BeautifulSoup

# --- Constants ---
CONFIG_FILE = 'config.yaml'
SOURCE_DIR = 'source_csv'
OUTPUT_DIR = 'output_csv'
DEFAULT_HMRC_URL = 'https://www.trade-tariff.service.gov.uk/exchange_rates/monthly'
DEFAULT_OUTPUT_FILENAME_TEMPLATE = 'hmrc_fxrate_{from_date}_{to_date}.csv'
LOG_FORMAT = '%(asctime)s - %(levelname)s - %(message)s'

# --- Logging Setup ---
logger = logging.getLogger(__name__)

# --- Exceptions ---
class ConfigError(Exception):
    pass

class ValidationError(Exception):
    pass

class DownloadError(Exception):
    pass

# --- Functions ---

def load_config(config_path: str) -> Dict:
    """Loads configuration from a YAML file."""
    if not os.path.exists(config_path):
        logger.warning(f"Config file {config_path} not found. Using defaults.")
        return {}
    
    try:
        with open(config_path, 'r') as f:
            config = yaml.safe_load(f)
            return config if config else {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Error parsing config file: {e}")

def parse_arguments():
    """Parses command-line arguments."""
    parser = argparse.ArgumentParser(description='Download and combine HMRC monthly FX rates.')
    
    parser.add_argument('--from', dest='start_month', required=True,
                        help='Start month in YYYYMM format (e.g., 202501)')
    parser.add_argument('--to', dest='end_month', required=False,
                        help='End month in YYYYMM format (e.g., 202503). Defaults to start_month.')
    parser.add_argument('--output_file', dest='output_file', required=False,
                        help='Output CSV file name.')
    
    return parser.parse_args()

def parse_date(date_str: str) -> datetime.date:
    """Parses YYYYMM string to a date object (first day of the month)."""
    try:
        return datetime.datetime.strptime(date_str, "%Y%m").date()
    except ValueError:
        raise ValueError(f"Invalid date format: {date_str}. Expected YYYYMM.")

def get_months_in_range(start_date: datetime.date, end_date: datetime.date) -> List[datetime.date]:
    """Returns a list of dates (1st of each month) inclusive between start and end."""
    months = []
    current = start_date.replace(day=1)
    end = end_date.replace(day=1) # Ensure we compare months
    
    while current <= end:
        months.append(current)
        # Move to next month
        if current.month == 12:
            current = current.replace(year=current.year + 1, month=1)
        else:
            current = current.replace(month=current.month + 1)
            
    return months

def get_csv_links(year: int, base_url: str) -> Dict[str, str]:
    """
    Scrapes the yearly page to map months to CSV URLs.
    Returns a dict: {'YYYY-M': 'url', ...} similar to how HMRC structures it usually?
    Actually, let's look at the structure we saw:
    Headers: "March 2025 monthly exchange rates"
    Links: "CSV 8.4 KB" -> .../monthly_csv_2025-3.csv
    
    We will map (Year, Month) -> URL
    """
    url = f"{base_url}?year={year}"
    logger.info(f"Fetching page for year {year}: {url}")
    try:
        response = requests.get(url)
        response.raise_for_status()
    except requests.RequestException as e:
        raise DownloadError(f"Failed to fetch page {url}: {e}")

    soup = BeautifulSoup(response.content, 'html.parser')
    links = {}
    
    # The structure seems to be Header -> Link
    # We can search for all links with text "CSV" or href containing "monthly_csv"
    
    # Based on view_content_chunk, links look like: .../monthly_csv_2025-3.csv
    # The pattern implies YYYY-M (no leading zero for month?)
    # Let's verify by finding all 'a' tags with href containing 'monthly_csv'
    
    for a in soup.find_all('a', href=True):
        href = a['href']
        if 'monthly_csv' in href:
            # Extract year and month from filename
            # Filename pattern likely: monthly_csv_YYYY-M.csv
            filename = os.path.basename(href)
            match = re.search(r'monthly_csv_(\d{4})-(\d{1,2})\.csv', filename)
            if match:
                y = int(match.group(1))
                m = int(match.group(2))
                full_url = urljoin(url, href)
                links[(y, m)] = full_url
    
    return links

def download_csv(url: str, output_path: str):
    """Downloads a file from a URL to a local path."""
    if os.path.exists(output_path):
        logger.info(f"File already exists, skipping download: {output_path}")
        return

    logger.info(f"Downloading {url} to {output_path}")
    try:
        response = requests.get(url)
        response.raise_for_status()
        with open(output_path, 'wb') as f:
            f.write(response.content)
    except requests.RequestException as e:
        raise DownloadError(f"Failed to download {url}: {e}")

def validate_csv(file_path: str, expected_year: int, expected_month: int):
    """
    Validates the CSV data.
    Checks if 'Start Date' and 'End Date' columns match the expected month.
    (HMRC CSV usually has 'Start Date' and 'End Date' columns, format often DD/MM/YYYY)
    """
    logger.info(f"Validating {file_path}")
    try:
        df = pd.read_csv(file_path)
    except Exception as e:
        raise ValidationError(f"Failed to read CSV {file_path}: {e}")
        
    # Check required columns
    # Column names might vary slightly, need to be robust.
    # Usual columns: Country Name, Currency Code, Currency Name, Exchange Rate, Start Date, End Date
    
    # Normalize headers
    df.columns = [c.strip() for c in df.columns]
    
    # Handle case variations for date columns
    column_mapping = {
        'Start date': 'Start Date',
        'End date': 'End Date',
        'start date': 'Start Date',
        'end date': 'End Date'
    }
    df.rename(columns=column_mapping, inplace=True)
    
    required_cols = ['Start Date', 'End Date']
    for col in required_cols:
        if col not in df.columns:
            raise ValidationError(f"Missing required column '{col}' in {file_path}. Found: {df.columns.tolist()}")

    # Parse dates
    # HMRC date format is typically DD/MM/YYYY
    try:
        df['Start Date'] = pd.to_datetime(df['Start Date'], dayfirst=True)
        df['End Date'] = pd.to_datetime(df['End Date'], dayfirst=True)
    except Exception as e:
        raise ValidationError(f"Date parsing error in {file_path}: {e}")

    # Validate range
    # All start dates should be 1st of expected month
    # All end dates should be last of expected month
    
    # Note: Sometimes rates are valid for longer, but usually monthly files are strict.
    # The requirement says: "if 202501 csv all start date must be 20250101, end date must be 20250131"
    
    expected_start = datetime.datetime(expected_year, expected_month, 1)
    
    # Calculate expected end
    next_month = expected_start.replace(day=28) + datetime.timedelta(days=4)
    expected_end = next_month - datetime.timedelta(days=next_month.day)
    
    # Check start dates
    if not (df['Start Date'] == expected_start).all():
        invalid_rows = df[df['Start Date'] != expected_start]
        raise ValidationError(f"Found invalid Start Dates in {file_path}. Expected {expected_start.date()}, found: {invalid_rows['Start Date'].unique()}")

    # Check end dates
    # Note: Sometimes end date might differ slightly? But user requirement is strict.
    if not (df['End Date'] == expected_end).all():
         invalid_rows = df[df['End Date'] != expected_end]
         raise ValidationError(f"Found invalid End Dates in {file_path}. Expected {expected_end.date()}, found: {invalid_rows['End Date'].unique()}")

    logger.info("Validation successful")

def process_csv(file_paths: List[str], currencies: Optional[List[str]], output_path: str):
    """
    Combines, filters, rounds, sorts, and saves CSVs.
    """
    logger.info(f"Processing {len(file_paths)} files...")
    all_dfs = []
    
    for fp in file_paths:
        try:
            # Re-read to ensure clean state after validation (or just keep in memory? better to re-read to be safe/simple)
            df = pd.read_csv(fp)
            all_dfs.append(df)
        except Exception as e:
             logger.error(f"Error reading {fp} during processing: {e}")
             raise

    if not all_dfs:
        logger.warning("No data to process.")
        return

    combined_df = pd.concat(all_dfs, ignore_index=True)
    
    # Normalize columns
    combined_df.columns = [c.strip() for c in combined_df.columns]
    
    # Handle case variations
    column_mapping = {
        'Start date': 'Start Date',
        'End date': 'End Date', 
        'start date': 'Start Date',
        'end date': 'End Date'
    }
    combined_df.rename(columns=column_mapping, inplace=True)
    
    # Filter Currencies
    if currencies:
        # Check column for currency code
        curr_col = 'Currency Code'
        if curr_col not in combined_df.columns:
             # Try fallback
             # Sometimes it might be different?
             pass
        
        if curr_col in combined_df.columns:
             combined_df = combined_df[combined_df[curr_col].isin(currencies)]
        else:
             logger.warning(f"Column '{curr_col}' not found. Skipping currency filtering.")

    # Round rates
    rate_col = 'Exchange Rate'
    if rate_col in combined_df.columns:
        combined_df[rate_col] = pd.to_numeric(combined_df[rate_col], errors='coerce').round(4)
    
    # Sort
    sort_cols = []
    if 'Start Date' in combined_df.columns:
         # Ensure datetime for sorting
         combined_df['Start Date'] = pd.to_datetime(combined_df['Start Date'], dayfirst=True)
         sort_cols.append('Start Date')
    
    if 'Currency Code' in combined_df.columns:
        sort_cols.append('Currency Code')
        
    if sort_cols:
        combined_df = combined_df.sort_values(by=sort_cols, ascending=[True, True])
    
    # Format dates to DD/MM/YYYY (UK standard)
    if 'Start Date' in combined_df.columns:
        combined_df['Start Date'] = combined_df['Start Date'].dt.strftime('%d/%m/%Y')
    
    # End Date might differ if not converted to dt yet (it was re-read as string)
    # Let's ensure it's formatted if it looks like a date, or just leave it if it's already DD/MM/YYYY string.
    # But for consistency, let's parse and format.
    if 'End Date' in combined_df.columns:
         try:
             combined_df['End Date'] = pd.to_datetime(combined_df['End Date'], dayfirst=True).dt.strftime('%d/%m/%Y')
         except:
             pass # Leave as is if parse fails

    # Save
    combined_df.to_csv(output_path, index=False)
    logger.info(f"Saved combined CSV to {output_path}")


def main():
    # Setup logging
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
    
    args = parse_arguments()
    config = load_config(CONFIG_FILE)
    
    start_str = args.start_month
    end_str = args.end_month if args.end_month else start_str
    
    try:
        start_date = parse_date(start_str)
        end_date = parse_date(end_str)
    except ValueError as e:
        logger.error(e)
        sys.exit(1)
        
    if start_date > end_date:
        logger.error("Start date cannot be after end date.")
        sys.exit(1)

    months_to_process = get_months_in_range(start_date, end_date)
    # years_needed = set(d.year for d in months_to_process) # Unused
    
    hmrc_url = config.get('hmrc_url', DEFAULT_HMRC_URL)
    currencies = config.get('currencies', []) # List or None/Empty
    
    # 1. Gather Links
    # We might need to cache links per year to avoid repeated requests if multiple months in same year
    year_links_cache = {}
    
    files_downloaded = []
    
    try:
        for d in months_to_process:
            y, m = d.year, d.month
            
            if y not in year_links_cache:
                year_links_cache[y] = get_csv_links(y, hmrc_url)
            
            links = year_links_cache[y]
            if (y, m) not in links:
                logger.error(f"No CSV link found for {y}-{m:02d}. Skipping.")
                continue
                
            csv_url = links[(y, m)]
            # Construct local filename
            filename = f"monthly_csv_{y}-{m:02d}.csv"
            local_path = os.path.join(SOURCE_DIR, filename)
            
            # 2. Download
            download_csv(csv_url, local_path)
            
            # 3. Validate
            try:
                validate_csv(local_path, y, m)
                files_downloaded.append(local_path)
            except ValidationError as ve:
                logger.error(f"Validation failed for {local_path}: {ve}")
                # Depending on strictness, we might want to stop or skip
                # "if not match, it should raise error" -> impliles stop?
                # "validate the data ... if not match, it should raise error"
                # Raising error generally means crashing or stopping.
                raise ve

        # 4. Process (Combine, Filter, Round, Save)
        if files_downloaded:
            if args.output_file:
                out_path = os.path.join(OUTPUT_DIR, args.output_file)
            else:
                out_name = DEFAULT_OUTPUT_FILENAME_TEMPLATE.format(from_date=start_str, to_date=end_str)
                out_path = os.path.join(OUTPUT_DIR, out_name)
            
            process_csv(files_downloaded, currencies, out_path)
        else:
            logger.warning("No valid files downloaded/processed.")
            
    except Exception as e:
        logger.error(f"An error occurred: {e}")
        sys.exit(1)

if __name__ == '__main__':
    main()
