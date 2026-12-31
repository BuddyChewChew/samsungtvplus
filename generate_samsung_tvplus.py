#!/usr/bin/env python3
"""
Samsung TV Plus M3U and EPG Generator for TiviMate
- Generates combined + per-region playlists
- EPG is stored compressed (.xml.gz) to stay under GitHub's 100 MB limit
- M3U headers include the EPG URL
"""

import os
import json
import gzip
import time
import random
import requests
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
APP_URL = "https://i.mjh.nz/SamsungTVPlus/.channels.json.gz"
EPG_URL = "https://i.mjh.nz/SamsungTVPlus/{region}.xml.gz"
PLAYBACK_URL = "https://jmp2.uk/{slug}"
TIMEOUT = (10, 30)  # (connect, read)

OUTPUT_DIR = Path("output")
REPO_OWNER = os.getenv("GITHUB_REPOSITORY_OWNER", "BuddyChewChew")
REPO_NAME = os.getenv("GITHUB_REPOSITORY", "BuddyChewChew/samsungtvplus").split("/")[-1]
BRANCH = os.getenv("GITHUB_REF_NAME", "main")

# Base URL for raw files on GitHub
RAW_BASE = f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/{BRANCH}/output"

# Environment overrides
DEFAULT_REGIONS = os.getenv("REGIONS", "all")          # "all" or comma-separated
DEFAULT_GROUPS = os.getenv("GROUPS", "")               # empty = all groups
INCLUDE_DRM = os.getenv("INCLUDE_DRM", "true").lower() == "true"
START_CHNO = int(os.getenv("START_CHNO", "1"))
SORT_BY = os.getenv("SORT_BY", "chno")                 # "chno" or "name"
GENERATE_REGIONS = os.getenv("GENERATE_REGIONS", "true").lower() == "true"

# Retry settings for rate-limiting / transient errors
MAX_RETRIES = 5
BASE_BACKOFF = 8          # seconds
MAX_BACKOFF = 90

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def download_and_decompress(url: str, retries: int = MAX_RETRIES) -> bytes:
    """Download a .gz URL and return decompressed bytes.
    Retries on 429 / 5xx with exponential backoff + jitter.
    """
    last_exc = None
    for attempt in range(retries + 1):
        try:
            print(f"Downloading {url}..." + (f" (attempt {attempt + 1})" if attempt else ""))
            resp = requests.get(url, timeout=TIMEOUT)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(
                    f"{resp.status_code} Client Error: {resp.reason} for url: {url}",
                    response=resp,
                )
            resp.raise_for_status()
            with gzip.GzipFile(fileobj=BytesIO(resp.content)) as gz:
                return gz.read()
        except (requests.RequestException, OSError) as e:
            last_exc = e
            if attempt >= retries:
                break
            # Exponential backoff with jitter; respect Retry-After if present
            retry_after = None
            if getattr(e, "response", None) is not None:
                ra = e.response.headers.get("Retry-After")
                if ra and ra.isdigit():
                    retry_after = int(ra)
            sleep_for = retry_after if retry_after is not None else min(
                MAX_BACKOFF, BASE_BACKOFF * (2 ** attempt) + random.uniform(0, 3)
            )
            print(f"  Transient error ({e}). Sleeping {sleep_for:.1f}s before retry...")
            time.sleep(sleep_for)
    raise last_exc

def get_channel_data() -> dict:
    data = download_and_decompress(APP_URL)
    return json.loads(data)

def get_epg_data(region: str = "all") -> bytes:
    url = EPG_URL.format(region=region)
    return download_and_decompress(url)

def filter_channels(data: dict, regions: list[str], groups: list[str]) -> dict:
    if regions == ["all"]:
        regions = list(data["regions"].keys())

    channels = {}
    for region in regions:
        if region in data["regions"]:
            channels.update(data["regions"][region].get("channels", {}))

    if groups:
        groups_lower = {g.lower() for g in groups}
        channels = {
            cid: ch
            for cid, ch in channels.items()
            if ch.get("group", "").lower() in groups_lower
        }
    return channels

def generate_m3u(
    data: dict,
    channels: dict,
    epg_filename: str,
    playlist_name: str = "Samsung TV Plus",
    sort_by_region: bool = False,
) -> str:
    """Generate M3U content with EPG URL in the header."""
    epg_url = f"{RAW_BASE}/{epg_filename}"
    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f'#PLAYLIST:{playlist_name}',
    ]

    def sort_key(item):
        channel_id, channel = item
        if sort_by_region:
            # Primary: region (stored in "group"), secondary: original SORT_BY
            region_key = channel.get("group", "").lower()
            if SORT_BY == "name":
                return (region_key, channel["name"].strip().lower())
            else:
                return (region_key, channel.get("chno", 999999))
        else:
            if SORT_BY == "name":
                return channel["name"].strip().lower()
            else:
                return channel.get("chno", 999999)

    sorted_channels = sorted(channels.items(), key=sort_key)

    current_chno = START_CHNO

    for channel_id, channel in sorted_channels:
        if channel.get("license_url") and not INCLUDE_DRM:
            continue

        # Use original channel ID for tvg-id / playback URL when present
        orig_id = channel.get("_original_id", channel_id)

        name = channel["name"]
        logo = channel.get("logo", "")
        group = channel.get("group", "")
        url = PLAYBACK_URL.format(slug=data["slug"].format(id=orig_id))

        if channel.get("license_url"):
            name = f"{name} [DRM]"

        if channel.get("chno") and START_CHNO == 1:
            chno = channel["chno"]
        else:
            chno = current_chno
            current_chno += 1

        extinf = (
            f'#EXTINF:-1 tvg-id="{orig_id}" '
            f'tvg-name="{name}" '
            f'tvg-logo="{logo}" '
            f'group-title="{group}" '
            f'tvg-chno="{chno}"'
        )
        if channel.get("license_url"):
            extinf += f' drm="true" license-url="{channel["license_url"]}"'
        extinf += f",{name}"

        lines.extend([extinf, url])

    return "\n".join(lines) + "\n"

def save_gzipped(content: bytes, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb") as f:
        f.write(content)
    print(f"Saved (gzipped): {path} ({path.stat().st_size / 1024 / 1024:.1f} MB)")

def save_text(content: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print(f"Saved: {path}")

def generate_readme(regions: list[str], channel_counts: dict) -> None:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        "# Samsung TV Plus for TiviMate",
        "",
        f"Generated on: {now} UTC",
        "",
        "## Combined (all regions)",
        "",
        f"- Playlist: [`samsung_tvplus_all.m3u`]({RAW_BASE}/samsung_tvplus_all.m3u)",
        f"- EPG (gzipped): [`samsung_tvplus_all.xml.gz`]({RAW_BASE}/samsung_tvplus_all.xml.gz)",
        "",
        "### TiviMate setup (combined)",
        "1. Settings → Playlists → Add playlist",
        f"   ```",
        f"   {RAW_BASE}/samsung_tvplus_all.m3u",
        f"   ```",
        "2. Settings → EPG → Add source",
        f"   ```",
        f"   {RAW_BASE}/samsung_tvplus_all.xml.gz",
        f"   ```",
        "   (Most players accept `.xml.gz` directly.)",
        "",
        "## Per-region playlists",
        "",
        "| Region | Playlist | EPG | Channels |",
        "|--------|----------|-----|----------|",
    ]

    for region in sorted(regions):
        if region == "all":
            continue
        count = channel_counts.get(region, 0)
        m3u = f"samsung_tvplus_{region}.m3u"
        xmlgz = f"samsung_tvplus_{region}.xml.gz"
        lines.append(
            f"| `{region}` | "
            f"[`{m3u}`]({RAW_BASE}/{m3u}) | "
            f"[`{xmlgz}`]({RAW_BASE}/{xmlgz}) | {count} |"
        )

    lines.extend(
        [
            "",
            "## Configuration used",
            f"- Regions: {DEFAULT_REGIONS}",
            f"- Groups: {DEFAULT_GROUPS or 'All'}",
            f"- Include DRM: {INCLUDE_DRM}",
            f"- Sort by: {SORT_BY}",
            "",
            "## Notes",
            "- DRM channels are marked with `[DRM]`.",
            "- EPG files are gzip-compressed to stay under GitHub’s 100 MB limit.",
            "- Playlist headers already contain the correct `url-tvg` / `x-tvg-url`.",
            "- Updated daily via GitHub Actions.",
        ]
    )

    save_text("\n".join(lines) + "\n", OUTPUT_DIR / "README.md")

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    print("Samsung TV Plus M3U/EPG Generator")
    print("=" * 50)

    regions_cfg = [r.strip() for r in DEFAULT_REGIONS.split(",") if r.strip()]
    groups = [g.strip() for g in DEFAULT_GROUPS.split(",") if g.strip()] if DEFAULT_GROUPS else []

    print(f"Regions config : {regions_cfg}")
    print(f"Groups         : {groups or 'All'}")
    print(f"Include DRM    : {INCLUDE_DRM}")
    print(f"Sort by        : {SORT_BY}")
    print(f"Per-region     : {GENERATE_REGIONS}")
    print()

    data = get_channel_data()
    available_regions = list(data.get("regions", {}).keys())
    print(f"Available regions ({len(available_regions)}): {', '.join(sorted(available_regions))}")

    # Decide which regions to process
    if regions_cfg == ["all"]:
        target_regions = available_regions
        also_generate_all = True
    else:
        target_regions = [r for r in regions_cfg if r in available_regions]
        also_generate_all = False

    channel_counts = {}
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    # Cache for the combined EPG so we never re-download it on fallback
    epg_all_content: bytes | None = None
    epg_all_name = "samsung_tvplus_all.xml.gz"

    # ------------------------------------------------------------------
    # 1. Combined "all" playlist + EPG  (sorted & grouped by region)
    # ------------------------------------------------------------------
    if also_generate_all or regions_cfg == ["all"]:
        print("\n--- Generating combined (all) ---")

        # Build channels tagged by region so we can sort/group by region
        all_channels = {}
        groups_lower = {g.lower() for g in groups} if groups else None

        for region in available_regions:
            region_channels = data["regions"][region].get("channels", {})
            for cid, ch in region_channels.items():
                if groups_lower and ch.get("group", "").lower() not in groups_lower:
                    continue
                # Unique key in case the same ID appears in multiple regions
                unique_key = f"{cid}-{region}"
                ch_copy = dict(ch)
                ch_copy["group"] = region.upper()          # group-title = region
                ch_copy["_original_id"] = cid              # keep real ID for URLs / tvg-id
                all_channels[unique_key] = ch_copy

        print(f"Channels: {len(all_channels)}")

        epg_all_content = get_epg_data("all")
        save_gzipped(epg_all_content, OUTPUT_DIR / epg_all_name)

        m3u_all = generate_m3u(
            data,
            all_channels,
            epg_filename=epg_all_name,
            playlist_name="Samsung TV Plus (All)",
            sort_by_region=True,          # sort by region
        )
        save_text(m3u_all, OUTPUT_DIR / "samsung_tvplus_all.m3u")
        channel_counts["all"] = len(all_channels)

    # ------------------------------------------------------------------
    # 2. Per-region playlists + EPGs
    # ------------------------------------------------------------------
    if GENERATE_REGIONS:
        for region in sorted(target_regions):
            print(f"\n--- Region: {region} ---")
            region_channels = filter_channels(data, [region], groups)
            if not region_channels:
                print("  (no channels after filtering – skipped)")
                continue

            print(f"Channels: {len(region_channels)}")
            channel_counts[region] = len(region_channels)

            # EPG for this region – retry on 429, fall back to cached "all" EPG
            epg_name = f"samsung_tvplus_{region}.xml.gz"
            try:
                epg_content = get_epg_data(region)
            except Exception as e:
                print(f"  Warning: could not download EPG for {region}: {e}")
                if epg_all_content is not None:
                    print("  Using previously downloaded 'all' EPG as fallback")
                    epg_content = epg_all_content
                else:
                    # Last resort: try to fetch "all" once more
                    try:
                        print("  Attempting to download 'all' EPG as fallback...")
                        epg_all_content = get_epg_data("all")
                        epg_content = epg_all_content
                    except Exception as e2:
                        print(f"  Fallback also failed ({e2}). Skipping EPG file for {region}.")
                        # Still write the M3U, just point it at the all EPG URL
                        epg_name = epg_all_name
                        epg_content = None

            if epg_content is not None:
                save_gzipped(epg_content, OUTPUT_DIR / epg_name)

            m3u = generate_m3u(
                data,
                region_channels,
                epg_filename=epg_name,
                playlist_name=f"Samsung TV Plus ({region.upper()})",
            )
            save_text(m3u, OUTPUT_DIR / f"samsung_tvplus_{region}.m3u")

            # Small polite pause between regions to reduce chance of 429
            time.sleep(1.5)

    # ------------------------------------------------------------------
    # README
    # ------------------------------------------------------------------
    generate_readme(
        regions=["all"] + sorted(target_regions) if also_generate_all else sorted(target_regions),
        channel_counts=channel_counts,
    )

    print("\nGeneration completed successfully!")
    print(f"Files written to: {OUTPUT_DIR.resolve()}")

    # Quick size summary
    print("\nFile sizes:")
    for f in sorted(OUTPUT_DIR.iterdir()):
        size = f.stat().st_size
        if size > 1024 * 1024:
            print(f"  {f.name}: {size / 1024 / 1024:.1f} MB")
        else:
            print(f"  {f.name}: {size / 1024:.1f} KB")

if __name__ == "__main__":
    main()
