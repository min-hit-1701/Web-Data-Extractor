#!/usr/bin/env python3

import sys, os, re, csv, time, argparse, urllib.parse
from collections import deque
import requests
from bs4 import BeautifulSoup
import phonenumbers
from urllib import robotparser
from tqdm import tqdm

USER_AGENT = "LabScraper/1.0 (+https://example.local)"

EMAIL_RE = re.compile(r'[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[A-Za-z]{2,}')
PHONE_CANDIDATE_RE = re.compile(r'(\+?\d[\d\-\s\(\)]{6,}\d)')

def normalise_url(base, link):
    return urllib.parse.urljoin(base, link.split('#')[0])

def same_domain(start_netloc, url):
    try:
        return urllib.parse.urlparse(url).netloc.endswith(start_netloc)
    except:
        return False

def can_fetch(robot_parser, user_agent, url):
    try:
        return robot_parser.can_fetch(user_agent, url)
    except:
        return True

def extract_meta_and_text(html, url):
    soup = BeautifulSoup(html, 'lxml')
    title = soup.title.string.strip() if soup.title and soup.title.string else ''
    desc = ''
    keywords = ''
    for m in soup.find_all('meta'):
        name = (m.get('name') or m.get('property') or '').lower()
        if 'description' in name and m.get('content'):
            desc = m.get('content').strip()
        if 'keywords' in name and m.get('content'):
            keywords = m.get('content').strip()
    text = soup.get_text(separator=' ', strip=True)
    return title, desc, keywords, text

def find_emails(text):
    return set(m.lower() for m in EMAIL_RE.findall(text))

def find_phones(text, default_region='VN'):
    found = set()
    for candidate in set(PHONE_CANDIDATE_RE.findall(text)):
        s = candidate.strip()
        try:
            for match in phonenumbers.PhoneNumberMatcher(s, default_region):
                found.add(phonenumbers.format_number(match.number, phonenumbers.PhoneNumberFormat.E164))
        except Exception:
            # fallback raw
            found.add(re.sub(r'\s+','',s))
    return found

def crawl(start_url, outprefix, max_depth=1, delay=1.0, respect_robots=True):
    parsed = urllib.parse.urlparse(start_url)
    base_netloc = parsed.netloc
    scheme = parsed.scheme
    base_root = f"{parsed.scheme}://{parsed.netloc}"

    # robots
    rp = robotparser.RobotFileParser()
    rp.set_url(urllib.parse.urljoin(base_root, '/robots.txt'))
    try:
        rp.read()
    except:
        # ignore errors
        pass

    visited = set()
    q = deque()
    q.append( (start_url, 0) )

    pages = []
    emails_all = set()
    phones_all = set()

    session = requests.Session()
    session.headers.update({'User-Agent': USER_AGENT})

    pbar = tqdm(total=0, unit='page', desc='Crawled', leave=True)
    while q:
        url, depth = q.popleft()
        if url in visited: 
            continue
        if depth > max_depth:
            continue
        visited.add(url)

        # robots check
        if respect_robots and not can_fetch(rp, USER_AGENT, url):
            # skip
            continue

        try:
            r = session.get(url, timeout=15)
            content_type = r.headers.get('Content-Type','')
            if r.status_code != 200 or 'html' not in content_type.lower():
                continue
            html = r.text
        except Exception as e:
            # skip on error
            continue

        title, desc, keywords, text = extract_meta_and_text(html, url)
        page_emails = find_emails(html + '\n' + text)
        page_phones = find_phones(html + '\n' + text)

        pages.append({
            'url': url,
            'title': title,
            'meta_description': desc,
            'meta_keywords': keywords,
            'emails': ';'.join(sorted(page_emails)),
            'phones': ';'.join(sorted(page_phones)),
            'status_code': r.status_code,
            'page_size': len(html)
        })
        emails_all.update(page_emails)
        phones_all.update(page_phones)

        # find links to follow (only same domain)
        soup = BeautifulSoup(html, 'lxml')
        for a in soup.find_all('a', href=True):
            link = normalise_url(url, a['href'])
            parsed_link = urllib.parse.urlparse(link)
            if parsed_link.scheme in ('http','https') and same_domain(base_netloc, link):
                if link not in visited:
                    q.append( (link, depth+1) )

        # politeness
        time.sleep(delay)
        pbar.total += 1
        pbar.update(1)

    pbar.close()

    # write CSVs
    os.makedirs(os.path.dirname(outprefix) if os.path.dirname(outprefix) != '' else '.', exist_ok=True)
    pages_csv = outprefix + '_pages.csv'
    emails_csv = outprefix + '_emails.csv'
    phones_csv = outprefix + '_phones.csv'
    with open(pages_csv, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=['url','title','meta_description','meta_keywords','emails','phones','status_code','page_size'])
        w.writeheader()
        for p in pages:
            w.writerow(p)
    with open(emails_csv, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['email'])
        for e in sorted(emails_all):
            w.writerow([e])
    with open(phones_csv, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['phone'])
        for ph in sorted(phones_all):
            w.writerow([ph])

    print("Saved:", pages_csv, emails_csv, phones_csv)
    return pages_csv, emails_csv, phones_csv

def main():
    parser = argparse.ArgumentParser(description='Crawl a site and extract meta, emails, phones.')
    parser.add_argument('start_url', help='Starting URL, e.g. https://example.com')
    parser.add_argument('outprefix', help='Output prefix or path (without extension)')
    parser.add_argument('--depth', type=int, default=1, help='Max crawl depth (0 = only start page)')
    parser.add_argument('--delay', type=float, default=1.0, help='Delay between requests (seconds)')
    parser.add_argument('--no-robots', action='store_true', help='Ignore robots.txt')
    parser.add_argument('--region', default='VN', help='Default region for phone parsing (VN, US, etc.)')
    args = parser.parse_args()

    global USER_AGENT
    USER_AGENT = "LabScraper/1.0 (+https://example.local)"

    # set region for phonenumbers usage in find_phones if needed (function currently uses VN default)
    crawl(args.start_url, args.outprefix, max_depth=args.depth, delay=args.delay, respect_robots=not args.no_robots)

if __name__ == '__main__':
    main()