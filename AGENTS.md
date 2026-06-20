# AGENTS.md - OLX Tech Deals

## What this does
Scrapes OLX India Hyderabad for PC/storage/monitor/ram deals. Prioritizes anything
listed below 70-85% of MSRP market price. Outputs: formatted Google Doc + email.

## Architecture (mirrors olx-deal-hunter exactly)
- Firecrawl via Composio MCP hits OLX internal API
- Remote sandbox extraction via base64-encoded Python
- MSRP-based legitimacy scoring per category
- 4-week freshness filter
- Seller trust scoring (KYC, elite, business, account age)
- Google Docs + Gmail notifications
- Dedup via seen deals DB

## Key config
- Location: Hyderabad (4058526)
- Min price: Rs.500
- Max age: 28 days
- Too good: <70% MSRP | Great: <85% MSRP
- Script: olx-tech-deals.py

## Categories in MSRP dict
HDDs: 1TB-8TB, NVMe SSD, SATA SSD, External SSD, DDR5 16-64GB,
monitors 24-32 inch, mechanical keyboards, gaming mice, AIO coolers,
PSUs, motherboards, PC cases, case fans.

## Cron
Schedule: 0 8 * * * (8:35 AM IST)
Script: olx-tech-deals.py
