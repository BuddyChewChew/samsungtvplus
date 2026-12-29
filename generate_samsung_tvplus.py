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

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def download_and_decompress(url: str) -> bytes:
    print(f"Downloading {url}...")
    resp = requests.get(url, timeout=TIMEOUT)
    resp.raise_for_status()
    with gzip.GzipFile(fileobj=BytesIO(resp.content)) as gz:
        return gz.read()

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
) -> str:
    """Generate M3U content with EPG URL in the header."""
    epg_url = f"{RAW_BASE}/{epg_filename}"
    lines = [
        f'#EXTM3U url-tvg="{epg_url}" x-tvg-url="{epg_url}"',
        f'#PLAYLIST:{playlist_name}',
    ]

    if SORT_BY == "name":
        sorted_channels = sorted(
            channels.items(), key=lambda x: x[1]["name"].strip().lower()
        )
    else:
        sorted_channels = sorted(
            channels.items(), key=lambda x: x[1].get("chno", 999999)
        )

    current_chno = START_CHNO

    for channel_id, channel in sorted_channels:
        if channel.get("license_url") and not INCLUDE_DRM:
            continue

        name = channel["name"]
        logo = channel.get("logo", "")
        group = channel.get("group", "")
        url = PLAYBACK_URL.format(slug=data["slug"].format(id=channel_id))

        if channel.get("license_url"):
            name = f"{name} [DRM]"

        if channel.get("chno") and START_CHNO == 1:
            chno = channel["chno"]
        else:
            chno = current_chno
            current_chno += 1

        extinf = (
            f'#EXTINF:-1 tvg-id="{channel_id}" '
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

    # ------------------------------------------------------------------
    # 1. Combined "all" playlist + EPG
    # ------------------------------------------------------------------
    if also_generate_all or regions_cfg == ["all"]:
        print("\n--- Generating combined (all) ---")
        all_channels = filter_channels(data, ["all"], groups)
        print(f"Channels: {len(all_channels)}")

        epg_all = get_epg_data("all")
        epg_all_name = "samsung_tvplus_all.xml.gz"
        save_gzipped(epg_all, OUTPUT_DIR / epg_all_name)

        m3u_all = generate_m3u(
            data,
            all_channels,
            epg_filename=epg_all_name,
            playlist_name="Samsung TV Plus (All)",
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

            # EPG for this region
            try:
                epg_content = get_epg_data(region)
            except Exception as e:
                print(f"  Warning: could not download EPG for {region}: {e}")
                epg_content = get_epg_data("all")

            epg_name = f"samsung_tvplus_{region}.xml.gz"
            save_gzipped(epg_content, OUTPUT_DIR / epg_name)

            m3u = generate_m3u(
                data,
                region_channels,
                epg_filename=epg_name,
                playlist_name=f"Samsung TV Plus ({region.upper()})",
            )
            save_text(m3u, OUTPUT_DIR / f"samsung_tvplus_{region}.m3u")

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
```

---

### File 2: `.github/workflows/generate-playlist.yml`

```yaml
name: Generate Samsung TV Plus Playlist

on:
  schedule:
    # Daily at 00:00 UTC
    - cron: "0 0 * * *"
  workflow_dispatch:          # manual trigger
  push:
    branches: [main]
    paths:
      - "generate_samsung_tvplus.py"
      - ".github/workflows/generate-playlist.yml"

permissions:
  contents: write             # needed to push the generated files

jobs:
  generate:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install requests

      - name: Generate playlists & compressed EPGs
        run: python generate_samsung_tvplus.py
        env:
          REGIONS: "all"                 # "all" or e.g. "us,uk,ca,de"
          GROUPS: ""                     # empty = every group
          INCLUDE_DRM: "true"
          START_CHNO: "1"
          SORT_BY: "chno"                # or "name"
          GENERATE_REGIONS: "true"       # also create per-region files
          # These two are automatically provided by GitHub Actions:
          # GITHUB_REPOSITORY_OWNER / GITHUB_REPOSITORY / GITHUB_REF_NAME

      - name: Show generated files
        run: |
          ls -lh output/
          echo "----"
          du -sh output/*

      - name: Commit and push changes
        run: |
          git config --local user.email "github-actions[bot]@users.noreply.github.com"
          git config --local user.name "github-actions[bot]"
          git add output/

          if git diff --staged --quiet; then
            echo "No changes to commit"
          else
            git commit -m "Update Samsung TV Plus playlists & EPGs – $(date -u '+%Y-%m-%d %H:%M:%S') UTC"
            git push
          fi
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}

      - name: Upload artifacts (optional)
        uses: actions/upload-artifact@v4
        with:
          name: samsung-tvplus-files
          path: output/
          retention-days: 14
