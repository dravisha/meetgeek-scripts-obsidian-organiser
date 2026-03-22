#!/usr/bin/env python3
"""
MeetGeek → Obsidian Transcript Downloader
==========================================
A simple script that downloads all your MeetGeek meeting transcripts
and saves them as nicely formatted Markdown files in your Obsidian vault.

Requirements:
    pip install requests

Usage:
    python meetgeek_to_obsidian.py

It will ask you for:
    1. Your MeetGeek API key (get it from MeetGeek app → Integrations → Public API)
    2. The full path to your Obsidian vault folder
"""

import requests
import os
import time
import re
from datetime import datetime


# ─── Configuration ───────────────────────────────────────────────────────────

BASE_URL = "https://api.meetgeek.ai/v1"
SLEEP_BETWEEN_CALLS = 1  # seconds between API calls to avoid rate limiting
MIN_YEAR = 2020           # only process meetings from this year onwards


# ─── Helper Functions ────────────────────────────────────────────────────────

def sanitize_filename(name):
    """
    Replace characters that are not allowed in file/folder names
    (on Windows or macOS) with underscores.
    """
    return re.sub(r'[\\/:*?"<>|]', "_", name).strip()


def parse_iso_datetime(iso_string):
    """
    Parse an ISO-format datetime string like '2026-01-15T10:30:00Z'
    into a Python datetime object. Handles several common formats.
    """
    if not iso_string:
        return None
    # Remove trailing 'Z' and replace with +00:00 for fromisoformat
    cleaned = iso_string.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        # Fallback: try stripping microseconds or other quirks
        try:
            return datetime.strptime(iso_string[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None


def format_duration(start_dt, end_dt):
    """
    Calculate and format the duration between two datetime objects.
    Returns a human-readable string like '45 minutes' or '1 hour 23 minutes'.
    """
    if not start_dt or not end_dt:
        return "Unknown"
    diff = end_dt - start_dt
    total_minutes = int(diff.total_seconds() / 60)
    if total_minutes < 1:
        return "Less than 1 minute"
    hours = total_minutes // 60
    minutes = total_minutes % 60
    parts = []
    if hours == 1:
        parts.append("1 hour")
    elif hours > 1:
        parts.append(f"{hours} hours")
    if minutes == 1:
        parts.append("1 minute")
    elif minutes > 1:
        parts.append(f"{minutes} minutes")
    return " ".join(parts) if parts else "0 minutes"


def api_get(endpoint, api_key, params=None):
    """
    Make a GET request to the MeetGeek API.
    Returns the JSON response, or None if something went wrong.
    """
    url = f"{BASE_URL}{endpoint}"
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        response = requests.get(url, headers=headers, params=params, timeout=30)
        if response.status_code == 200:
            return response.json()
        elif response.status_code == 401:
            print(f"  [Error] Unauthorized – check your API key. (endpoint: {endpoint})")
            return None
        elif response.status_code == 404:
            # Meeting data might not be available yet
            return None
        elif response.status_code == 410:
            # Resource is gone (deleted meeting)
            return None
        elif response.status_code == 429:
            print("  [Warning] Rate limited. Waiting 10 seconds before retrying...")
            time.sleep(10)
            return api_get(endpoint, api_key, params)  # retry once
        else:
            print(f"  [Error] API returned status {response.status_code} for {endpoint}")
            return None
    except requests.exceptions.Timeout:
        print(f"  [Error] Request timed out for {endpoint}")
        return None
    except requests.exceptions.ConnectionError:
        print(f"  [Error] Connection error for {endpoint}. Check your internet.")
        return None
    except Exception as e:
        print(f"  [Error] Unexpected error: {e}")
        return None


# ─── Data Fetching Functions ─────────────────────────────────────────────────

def fetch_all_meetings(api_key):
    """
    Fetch ALL past meetings from MeetGeek, handling pagination.
    Returns a list of meeting objects.
    """
    all_meetings = []
    cursor = None

    print("\nFetching your meetings from MeetGeek...")

    while True:
        params = {"limit": 500}
        if cursor:
            params["cursor"] = cursor

        data = api_get("/meetings", api_key, params=params)
        if data is None:
            if not all_meetings:
                print("[Error] Could not fetch meetings. Please check your API key.")
            break

        # The API returns meetings in a list – the key might be "meetings" or
        # the response might be a list directly. Handle both cases.
        meetings = []
        if isinstance(data, list):
            meetings = data
        elif isinstance(data, dict):
            # Try common keys the API might use
            meetings = data.get("meetings", data.get("data", data.get("results", [])))

        if not meetings:
            break

        all_meetings.extend(meetings)
        print(f"  Fetched {len(all_meetings)} meetings so far...")

        # Check for pagination cursor
        if isinstance(data, dict):
            pagination = data.get("pagination", {})
            next_cursor = pagination.get("next_cursor")
            if next_cursor:
                cursor = next_cursor
                time.sleep(SLEEP_BETWEEN_CALLS)
                continue

        # No more pages
        break

    print(f"  Total meetings found: {len(all_meetings)}")
    return all_meetings


def fetch_meeting_details(meeting_id, api_key):
    """Fetch detailed info for a single meeting."""
    return api_get(f"/meetings/{meeting_id}", api_key)


def fetch_meeting_summary(meeting_id, api_key):
    """Fetch the AI-generated summary for a meeting."""
    return api_get(f"/meetings/{meeting_id}/summary", api_key)


def fetch_meeting_highlights(meeting_id, api_key):
    """Fetch AI-generated highlights for a meeting."""
    return api_get(f"/meetings/{meeting_id}/highlights", api_key)


def fetch_full_transcript(meeting_id, api_key):
    """
    Fetch ALL transcript sentences for a meeting, handling pagination.
    Returns a list of sentence objects.
    """
    all_sentences = []
    cursor = None

    while True:
        params = {"limit": 500}
        if cursor:
            params["cursor"] = cursor

        data = api_get(f"/meetings/{meeting_id}/transcript", api_key, params=params)
        if data is None:
            break

        # Extract sentences from response
        sentences = []
        if isinstance(data, list):
            sentences = data
        elif isinstance(data, dict):
            sentences = data.get("sentences", data.get("data", data.get("results", [])))

        if not sentences:
            break

        all_sentences.extend(sentences)

        # Check for next page
        if isinstance(data, dict):
            pagination = data.get("pagination", {})
            next_cursor = pagination.get("next_cursor")
            if next_cursor:
                cursor = next_cursor
                time.sleep(SLEEP_BETWEEN_CALLS)
                continue

        break

    return all_sentences


# ─── Markdown Generation ─────────────────────────────────────────────────────

def build_markdown(meeting, details, summary_data, highlights_data, sentences):
    """
    Build a nicely formatted Markdown string for an Obsidian note.
    """
    # ── Extract meeting info ──
    title = (
        meeting.get("title")
        or (details or {}).get("title")
        or "Untitled Meeting"
    )

    # Parse start and end times
    start_str = (
        meeting.get("timestamp_start_utc")
        or meeting.get("start_time")
        or meeting.get("startTime")
        or meeting.get("date")
        or (details or {}).get("timestamp_start_utc")
        or (details or {}).get("start_time")
        or (details or {}).get("startTime")
        or (details or {}).get("date")
        or ""
    )
    end_str = (
        meeting.get("timestamp_end_utc")
        or meeting.get("end_time")
        or meeting.get("endTime")
        or (details or {}).get("timestamp_end_utc")
        or (details or {}).get("end_time")
        or (details or {}).get("endTime")
        or ""
    )

    start_dt = parse_iso_datetime(start_str)
    end_dt = parse_iso_datetime(end_str)

    date_str = start_dt.strftime("%Y-%m-%d") if start_dt else "Unknown"
    human_date = start_dt.strftime("%B %d, %Y") if start_dt else "Unknown"
    duration = format_duration(start_dt, end_dt)

    # Participants – could be a list of dicts or strings
    raw_participants = (
        meeting.get("participants")
        or meeting.get("attendees")
        or (details or {}).get("participants")
        or (details or {}).get("attendees")
        or []
    )
    participants = []
    for p in raw_participants:
        if isinstance(p, str):
            participants.append(p)
        elif isinstance(p, dict):
            name = p.get("name") or p.get("email") or p.get("displayName") or "Unknown"
            participants.append(name)
    participants_str = ", ".join(participants) if participants else "Not available"

    meeting_id = meeting.get("id") or meeting.get("meeting_id") or ""

    # ── Extract summary text ──
    summary_text = ""
    if summary_data:
        if isinstance(summary_data, str):
            summary_text = summary_data
        elif isinstance(summary_data, dict):
            summary_text = (
                summary_data.get("summary")
                or summary_data.get("text")
                or summary_data.get("content")
                or ""
            )
            # If summary is a list of sections/points
            if isinstance(summary_text, list):
                parts = []
                for item in summary_text:
                    if isinstance(item, str):
                        parts.append(f"- {item}")
                    elif isinstance(item, dict):
                        heading = item.get("title") or item.get("heading") or ""
                        body = item.get("text") or item.get("content") or item.get("body") or ""
                        if heading:
                            parts.append(f"### {heading}")
                        if body:
                            if isinstance(body, list):
                                for b in body:
                                    parts.append(f"- {b}")
                            else:
                                parts.append(body)
                summary_text = "\n".join(parts)
            # Check for action items
            action_items = summary_data.get("action_items") or summary_data.get("actionItems") or []
            if action_items:
                summary_text += "\n\n### Action Items\n"
                for item in action_items:
                    if isinstance(item, str):
                        summary_text += f"- [ ] {item}\n"
                    elif isinstance(item, dict):
                        text = item.get("text") or item.get("content") or item.get("description") or str(item)
                        assignee = item.get("assignee") or item.get("owner") or ""
                        if assignee:
                            summary_text += f"- [ ] {text} (assigned to: {assignee})\n"
                        else:
                            summary_text += f"- [ ] {text}\n"

    if not summary_text:
        summary_text = "*No summary available for this meeting.*"

    # ── Extract highlights ──
    highlights_text = ""
    if highlights_data:
        highlights_list = []
        if isinstance(highlights_data, list):
            highlights_list = highlights_data
        elif isinstance(highlights_data, dict):
            highlights_list = (
                highlights_data.get("highlights")
                or highlights_data.get("data")
                or highlights_data.get("results")
                or []
            )

        if highlights_list:
            hl_parts = []
            for hl in highlights_list:
                if isinstance(hl, str):
                    hl_parts.append(f"- {hl}")
                elif isinstance(hl, dict):
                    text = hl.get("text") or hl.get("content") or hl.get("description") or ""
                    speaker = hl.get("speaker") or ""
                    if text:
                        if speaker:
                            hl_parts.append(f"- **{speaker}:** {text}")
                        else:
                            hl_parts.append(f"- {text}")
            highlights_text = "\n".join(hl_parts)

    # ── Format transcript ──
    transcript_lines = []
    last_speaker = None
    for s in sentences:
        if isinstance(s, dict):
            speaker = s.get("speaker") or s.get("speakerName") or "Unknown Speaker"
            text = s.get("transcript") or s.get("text") or s.get("content") or ""
        elif isinstance(s, str):
            speaker = "Unknown Speaker"
            text = s
        else:
            continue

        if not text.strip():
            continue

        # Group consecutive sentences from the same speaker
        if speaker != last_speaker:
            if transcript_lines:
                transcript_lines.append("")  # blank line between speakers
            transcript_lines.append(f"**{speaker}:** {text.strip()}")
            last_speaker = speaker
        else:
            # Same speaker continues – append to their block
            transcript_lines.append(text.strip())

    transcript_text = "\n".join(transcript_lines) if transcript_lines else "*No transcript available for this meeting.*"

    # ── Build the full Markdown document ──
    md = f"""---
title: "{title}"
date: {date_str}
participants: "{participants_str}"
meeting_id: "{meeting_id}"
---

# {title}

**Date:** {human_date}
**Duration:** {duration}
**Participants:** {participants_str}

---

## Summary

{summary_text}
"""

    # Add highlights section only if we have highlights
    if highlights_text:
        md += f"""
---

## Highlights

{highlights_text}
"""

    md += f"""
---

## Transcript

{transcript_text}
"""

    return md


# ─── Main Script ──────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("  MeetGeek → Obsidian Transcript Downloader")
    print("=" * 60)
    print()
    print("This script downloads your MeetGeek meeting transcripts")
    print("and saves them as Markdown files in your Obsidian vault.")
    print()

    # ── Step 1: Get user inputs ──
    api_key = input("Enter your MeetGeek API key: ").strip()
    if not api_key:
        print("No API key provided. Exiting.")
        return

    vault_path = input("Enter the full path to your Obsidian vault folder: ").strip()
    # Remove surrounding quotes if user copied a path with quotes
    vault_path = vault_path.strip("'\"")
    if not vault_path:
        print("No vault path provided. Exiting.")
        return

    if not os.path.isdir(vault_path):
        print(f"The folder '{vault_path}' does not exist.")
        create = input("Would you like to create it? (yes/no): ").strip().lower()
        if create in ("yes", "y"):
            try:
                os.makedirs(vault_path, exist_ok=True)
                print(f"Created folder: {vault_path}")
            except Exception as e:
                print(f"Could not create folder: {e}")
                return
        else:
            print("Exiting.")
            return

    # ── Step 2: Fetch all meetings ──
    all_meetings = fetch_all_meetings(api_key)
    if not all_meetings:
        print("\nNo meetings found. This could mean:")
        print("  - Your API key is invalid")
        print("  - You have no recorded meetings in MeetGeek")
        print("  - The API region is wrong (try a different base URL)")
        return

    # ── Step 3: Filter meetings from MIN_YEAR onwards ──
    eligible_meetings = []
    for m in all_meetings:
        start_str = (
            m.get("timestamp_start_utc")
            or m.get("start_time")
            or m.get("startTime")
            or m.get("date")
            or m.get("created_at")
            or m.get("createdAt")
            or m.get("scheduled_at")
            or m.get("scheduledAt")
            or m.get("start")
            or m.get("time")
            or m.get("timestamp")
            or ""
        )
        start_dt = parse_iso_datetime(start_str)
        if start_dt and start_dt.year >= MIN_YEAR:
            eligible_meetings.append((m, start_dt))

    if not eligible_meetings:
        print(f"\nNo meetings found from {MIN_YEAR} onwards.")
        print(f"Total meetings fetched: {len(all_meetings)}")
        if all_meetings:
            # Show the date range we found
            dates = []
            for m in all_meetings:
                s = (m.get("timestamp_start_utc") or m.get("start_time") or m.get("startTime") or m.get("date")
                     or m.get("created_at") or m.get("createdAt")
                     or m.get("scheduled_at") or m.get("scheduledAt")
                     or m.get("start") or m.get("time") or m.get("timestamp") or "")
                dt = parse_iso_datetime(s)
                if dt:
                    dates.append(dt)
            if dates:
                print(f"Your meetings range from {min(dates).strftime('%Y-%m-%d')} to {max(dates).strftime('%Y-%m-%d')}")
        return

    print(f"\nFound {len(eligible_meetings)} meetings from {MIN_YEAR} onwards.")

    # ── Step 4: Process each meeting ──
    processed = 0
    skipped = 0
    errors = 0
    total = len(eligible_meetings)

    for idx, (meeting, start_dt) in enumerate(eligible_meetings, 1):
        meeting_id = meeting.get("id") or meeting.get("meeting_id") or ""
        title = meeting.get("title") or "Untitled Meeting"

        print(f"\nProcessing meeting {idx} of {total}: {title}...")

        if not meeting_id:
            print("  [Skip] No meeting ID found, skipping.")
            skipped += 1
            continue

        # ── Determine folder path ──
        year = start_dt.year
        month_abbr = start_dt.strftime("%b").lower()  # e.g., "jan"
        year_folder = f"Meetings {year}"
        month_folder = f"{month_abbr} {year}"  # e.g., "jan 2026"

        folder_path = os.path.join(vault_path, year_folder, month_folder)
        os.makedirs(folder_path, exist_ok=True)

        # ── Determine filename ──
        date_str = start_dt.strftime("%Y-%m-%d")
        safe_title = sanitize_filename(title) if title != "Untitled Meeting" else "Meeting"
        # Trim excessively long titles
        if len(safe_title) > 100:
            safe_title = safe_title[:100].rstrip()
        filename = f"{safe_title} - {date_str}.md"
        file_path = os.path.join(folder_path, filename)

        # Skip if file already exists (avoid duplicates)
        if os.path.exists(file_path):
            print(f"  [Skip] File already exists: {filename}")
            skipped += 1
            continue

        # ── Fetch meeting details, summary, highlights, and transcript ──
        try:
            time.sleep(SLEEP_BETWEEN_CALLS)
            details = fetch_meeting_details(meeting_id, api_key)

            time.sleep(SLEEP_BETWEEN_CALLS)
            summary_data = fetch_meeting_summary(meeting_id, api_key)

            time.sleep(SLEEP_BETWEEN_CALLS)
            highlights_data = fetch_meeting_highlights(meeting_id, api_key)

            time.sleep(SLEEP_BETWEEN_CALLS)
            sentences = fetch_full_transcript(meeting_id, api_key)

            if not sentences:
                print(f"  [Skip] No transcript available yet for this meeting.")
                skipped += 1
                continue

            # ── Build and save the Markdown file ──
            markdown_content = build_markdown(
                meeting, details, summary_data, highlights_data, sentences
            )

            with open(file_path, "w", encoding="utf-8") as f:
                f.write(markdown_content)

            print(f"  [Saved] {filename}")
            processed += 1

        except Exception as e:
            print(f"  [Error] Failed to process this meeting: {e}")
            errors += 1

    # ── Step 5: Print final summary ──
    print("\n" + "=" * 60)
    print(f"  Done! Processed {processed} meetings.")
    print(f"  Skipped: {skipped}")
    if errors:
        print(f"  Errors: {errors}")
    print(f"  Files saved to: {vault_path}")
    print("=" * 60)


if __name__ == "__main__":
    main()
