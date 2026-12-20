#!/usr/bin/env python3
"""
Local Admin Server (Flask)
==========================
Serves the static site locally and exposes admin API endpoints for
metadata refresh and library edits.

Usage:
    OMDB_API_KEY=your_key python3 server.py
    Then open http://localhost:8080
"""

import json
import os
from pathlib import Path
from difflib import SequenceMatcher

import requests
from flask import Flask, jsonify, request, send_from_directory

BASE_DIR = Path(__file__).parent.resolve()
DATA_FILE = BASE_DIR / "data" / "library.json"

OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "")
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "")

TMDB_BASE    = "https://api.themoviedb.org/3"
TMDB_IMG     = "https://image.tmdb.org/t/p/w500"

# India OTT provider id → display name (subset of ott_locator.py catalogue)
INDIA_OTT_PROVIDERS = {
    8: "Netflix", 119: "Amazon Prime Video", 122: "Disney+ Hotstar",
    220: "JioCinema", 237: "SonyLIV", 232: "Zee5", 121: "Voot",
    505: "MX Player", 532: "Aha", 350: "Apple TV+", 191: "MUBI",
    615: "Sun NXT", 444: "Hoichoi",
}

WIKIDATA_SEARCH = "https://www.wikidata.org/w/api.php"
WIKIDATA_ENTITY = "https://www.wikidata.org/wiki/Special:EntityData/{qid}.json"
WIKIPEDIA_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"

app = Flask(__name__, static_folder=None)


def load_library():
    if not DATA_FILE.exists():
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return []


def save_library(data):
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = DATA_FILE.with_suffix(".tmp")
    with open(tmp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)
        f.write("\n")
    tmp_file.replace(DATA_FILE)


def normalize_title(value):
    return "".join(ch for ch in value.lower() if ch.isalnum())


def _omdb_get(params):
    if not OMDB_API_KEY:
        return None
    try:
        resp = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        if data.get("Response") == "True":
            return data
    except Exception:
        return None
    return None


def fetch_omdb_by_id(imdb_id):
    if not imdb_id:
        return None
    return _omdb_get({"apikey": OMDB_API_KEY, "i": imdb_id, "plot": "short"})


def fetch_omdb_by_title(title, media_type):
    params = {"apikey": OMDB_API_KEY, "t": title, "plot": "short"}
    if media_type:
        params["type"] = media_type
    data = _omdb_get(params)
    if data:
        return data

    try:
        params = {"apikey": OMDB_API_KEY, "s": title}
        if media_type:
            params["type"] = media_type
        resp = requests.get("https://www.omdbapi.com/", params=params, timeout=10)
        resp.raise_for_status()
        payload = resp.json()
        if payload.get("Response") != "True":
            return None
        candidates = payload.get("Search", [])
        if not candidates:
            return None
        target = normalize_title(title)
        best = None
        best_score = 0
        for c in candidates:
            score = SequenceMatcher(None, target, normalize_title(c.get("Title", ""))).ratio()
            if score > best_score:
                best_score = score
                best = c
        if best and best_score >= 0.72:
            return fetch_omdb_by_id(best.get("imdbID"))
    except Exception:
        return None
    return None


def wikidata_search(title, media_type):
    try:
        params = {
            "action": "wbsearchentities",
            "search": title,
            "language": "en",
            "format": "json",
            "limit": 5,
        }
        r = requests.get(WIKIDATA_SEARCH, params=params, timeout=10)
        r.raise_for_status()
        results = r.json().get("search", [])
        if not results:
            return None

        for item in results:
            desc = (item.get("description") or "").lower()
            if media_type == "movie" and "film" in desc:
                return item.get("id")
            if media_type == "series" and ("television" in desc or "tv" in desc or "series" in desc):
                return item.get("id")

        return results[0].get("id")
    except Exception:
        return None


def wikidata_entity(qid):
    try:
        r = requests.get(WIKIDATA_ENTITY.format(qid=qid), timeout=10)
        r.raise_for_status()
        return r.json()["entities"][qid]
    except Exception:
        return None


def entity_claim(claims, pid):
    claim = claims.get(pid, [])
    if not claim:
        return None
    mainsnak = claim[0].get("mainsnak", {})
    datavalue = mainsnak.get("datavalue", {})
    return datavalue.get("value")


def wikipedia_summary(title):
    try:
        r = requests.get(WIKIPEDIA_SUMMARY.format(title=title.replace(" ", "%20")), timeout=10)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception:
        return None


def fetch_wikidata_fallback(title, media_type):
    qid = wikidata_search(title, media_type)
    if not qid:
        return {}
    entity = wikidata_entity(qid)
    if not entity:
        return {}

    claims = entity.get("claims", {})
    imdb_id = entity_claim(claims, "P345")
    runtime = entity_claim(claims, "P2047")
    sitelinks = entity.get("sitelinks", {})
    wikipedia_title = sitelinks.get("enwiki", {}).get("title")

    meta = {}
    if imdb_id:
        meta["imdb_id"] = imdb_id
    if wikipedia_title:
        meta["wikipedia"] = f"https://en.wikipedia.org/wiki/{wikipedia_title.replace(' ', '_')}"
        summary = wikipedia_summary(wikipedia_title)
        if summary and summary.get("extract"):
            meta["plot"] = summary.get("extract")
    if runtime and isinstance(runtime, dict):
        amount = runtime.get("amount")
        if amount:
            meta["runtime"] = f"{amount.replace('+', '')} min"

    return meta


# ─── TMDB helpers (used by /api/enrich) ──────────────────────────────────────

def _tmdb_get(path, params=None):
    if not TMDB_API_KEY:
        return None
    p = {"api_key": TMDB_API_KEY, "language": "en-US", **(params or {})}
    try:
        r = requests.get(f"{TMDB_BASE}{path}", params=p, timeout=10)
        r.raise_for_status()
        return r.json()
    except Exception:
        return None


def _tmdb_search(title, media_type):
    endpoint = "/search/movie" if media_type == "Movie" else "/search/tv"
    data = _tmdb_get(endpoint, {"query": title, "include_adult": False})
    return (data or {}).get("results", [])


def _tmdb_detail(tmdb_id, media_type):
    media = "movie" if media_type == "Movie" else "tv"
    return _tmdb_get(f"/{media}/{tmdb_id}")


def _tmdb_external_ids(tmdb_id, media_type):
    media = "movie" if media_type == "Movie" else "tv"
    data  = _tmdb_get(f"/{media}/{tmdb_id}/external_ids")
    return (data or {}).get("imdb_id")


def _tmdb_ott_india(tmdb_id, media_type):
    media   = "movie" if media_type == "Movie" else "tv"
    data    = _tmdb_get(f"/{media}/{tmdb_id}/watch/providers")
    in_data = (data or {}).get("results", {}).get("IN", {})
    link    = in_data.get("link", "")

    options = []
    seen: set = set()
    for ott_type in ("flatrate", "free", "ads", "rent", "buy"):
        for p in in_data.get(ott_type, []):
            pid = p.get("provider_id")
            if pid in seen:
                continue
            seen.add(pid)
            name = INDIA_OTT_PROVIDERS.get(pid) or p.get("provider_name", f"Provider {pid}")
            logo = ("https://image.tmdb.org/t/p/original" + p["logo_path"]) if p.get("logo_path") else None
            options.append({
                "provider":    name,
                "provider_id": pid,
                "type":        ott_type,
                "logo_url":    logo,
            })
    return options, link


# ─── Rating normalization & weighted score (inline, mirrors enrich_library.py) ─

def _to_float(v):
    if v is None:
        return None
    s = str(v).replace("%", "").strip()
    if s in ("", "N/A", "—", "null"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _compute_weighted_score(item):
    imdb = _to_float(item.get("imdb_rating") or item.get("imdbRating"))
    rt   = _to_float(item.get("rotten_tomatoes") or item.get("rottenTomatoes"))
    lb   = _to_float(item.get("letterboxd_rating"))

    rt_n = (rt  / 10) if rt  is not None else None
    lb_n = (lb  *  2) if lb  is not None else None

    parts = []
    if imdb is not None: parts.append((imdb * 0.4, 0.4))
    if rt_n  is not None: parts.append((rt_n * 0.3, 0.3))
    if lb_n  is not None: parts.append((lb_n * 0.3, 0.3))

    if not parts:
        return None
    score = sum(p[0] for p in parts) / sum(p[1] for p in parts)
    return round(min(score, 10.0), 2)


def refresh_metadata(item):
    title = item.get("title", "")
    media_type = "movie" if item.get("type", "Movie") == "Movie" else "series"

    omdb = None
    if OMDB_API_KEY:
        if item.get("imdbID"):
            omdb = fetch_omdb_by_id(item.get("imdbID"))
        if not omdb:
            omdb = fetch_omdb_by_title(title, media_type)

    ratings = {}
    if omdb:
        ratings = {r.get("Source"): r.get("Value") for r in omdb.get("Ratings", [])}

    meta = {
        "imdbID": omdb.get("imdbID") if omdb else item.get("imdbID"),
        "imdb_rating": omdb.get("imdbRating") if omdb else "",
        "metascore": omdb.get("Metascore") if omdb else "",
        "rotten_tomatoes": ratings.get("Rotten Tomatoes", ""),
        "plot": omdb.get("Plot") if omdb else "",
        "runtime": omdb.get("Runtime") if omdb else "",
    }

    # Fallback/Enhancement via Wikidata (The "custom script" logic)
    # We try this if we are missing data OR if the user asked for a refresh (which is this function).
    # We prioritize Wikidata for Plot if OMDB's is short or missing.
    wiki_meta = fetch_wikidata_fallback(title, media_type)
    
    if wiki_meta:
        # Fill missing fields
        for key, value in wiki_meta.items():
            if not meta.get(key):
                meta[key] = value
        
        # specific overwrite logic
        if wiki_meta.get("plot") and len(wiki_meta.get("plot")) > len(meta.get("plot", "")):
            meta["plot"] = wiki_meta["plot"]
        if wiki_meta.get("wikipedia"):
             meta["wikipedia"] = wiki_meta["wikipedia"]

    meta["imdb_id"] = meta.get("imdbID") or meta.get("imdb_id")

    item["imdbID"] = meta.get("imdbID") or item.get("imdbID")
    item["plot"] = meta.get("plot") or item.get("plot")
    item["runtime"] = meta.get("runtime") or item.get("runtime")
    item["imdbRating"] = meta.get("imdb_rating") or item.get("imdbRating")
    item["metascore"] = meta.get("metascore") or item.get("metascore")
    item["rottenTomatoes"] = meta.get("rotten_tomatoes") or item.get("rottenTomatoes")
    item["wikipedia"] = meta.get("wikipedia") or item.get("wikipedia")

    return meta


@app.after_request
def add_cors_headers(response):
    origin = request.headers.get("Origin", "")
    if origin.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")) or origin in (
        "http://127.0.0.1",
        "http://localhost",
        "http://[::1]",
    ):
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


@app.route("/")
def index():
    return send_from_directory(str(BASE_DIR), "index.html")


@app.route("/<path:path>")
def static_files(path):
    return send_from_directory(str(BASE_DIR), path)


@app.route("/api/health")
def api_health():
    lib = load_library()
    return jsonify({
        "status": "ok",
        "mode": "local",
        "library_count": len(lib),
        "omdb_configured": bool(OMDB_API_KEY),
        "tmdb_configured": bool(TMDB_API_KEY),
    })


@app.route("/api/library", methods=["GET"])
def api_library():
    return jsonify(load_library())


@app.route("/api/library", methods=["POST"])
def api_add_item():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Invalid JSON payload"}), 400
    title = (body.get("title") or "").strip()
    if not title:
        return jsonify({"error": "Title is required"}), 400

    library = load_library()
    max_id = max((item.get("id", 0) for item in library), default=0)

    # Validate rating
    raw_rating = body.get("rating", 0)
    try:
        rating = float(raw_rating)
        rating = max(0.0, min(10.0, rating))
    except (ValueError, TypeError):
        rating = 0.0

    media_type = body.get("type", "Movie")
    if media_type not in ("Movie", "Series"):
        media_type = "Movie"

    status = body.get("status", "Plan to Watch")
    if status not in ("Watched", "Plan to Watch", "Recommended"):
        status = "Plan to Watch"

    item = {
        "id": max_id + 1,
        "title": title,
        "type": media_type,
        "status": status,
        "language": body.get("language", "English"),
        "rating": rating,
        "genres": body.get("genres") if isinstance(body.get("genres"), list) else [],
        "imdbID": body.get("imdbID"),
        "tags": body.get("tags") if isinstance(body.get("tags"), list) else []
    }
    library.append(item)
    save_library(library)
    return jsonify(item), 201


@app.route("/api/library/<int:item_id>", methods=["PUT"])
def api_update_item(item_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Invalid JSON payload"}), 400

    library = load_library()
    for i, item in enumerate(library):
        if item.get("id") == item_id:
            title = body.get("title", item.get("title", "")).strip()
            if not title:
                return jsonify({"error": "Title cannot be empty"}), 400

            raw_rating = body.get("rating", item.get("rating", 0))
            try:
                rating = float(raw_rating)
                rating = max(0.0, min(10.0, rating))
            except (ValueError, TypeError):
                rating = item.get("rating", 0)

            genres = body.get("genres", item.get("genres", []))
            tags = body.get("tags", item.get("tags", []))

            library[i] = {
                **item,
                "title": title,
                "type": body.get("type", item.get("type", "Movie")),
                "status": body.get("status", item.get("status", "Plan to Watch")),
                "language": body.get("language", item.get("language", "English")),
                "rating": rating,
                "genres": genres if isinstance(genres, list) else item.get("genres", []),
                "imdbID": body.get("imdbID", item.get("imdbID")),
                "tags": tags if isinstance(tags, list) else item.get("tags", [])
            }
            save_library(library)
            return jsonify(library[i])
    return jsonify({"error": "Item not found"}), 404


@app.route("/api/library/<int:item_id>", methods=["DELETE"])
def api_delete_item(item_id):
    library = load_library()
    new_library = [item for item in library if item["id"] != item_id]
    if len(new_library) == len(library):
        return jsonify({"error": "Item not found"}), 404
    save_library(new_library)
    return jsonify({"deleted": item_id})


@app.route("/api/refresh_metadata/<int:item_id>", methods=["POST"])
def api_refresh_metadata(item_id):
    library = load_library()
    for item in library:
        if item["id"] == item_id:
            meta = refresh_metadata(item)
            save_library(library)
            return jsonify({"item": meta})
    return jsonify({"error": "Item not found"}), 404


@app.route("/api/enrich/<int:item_id>", methods=["POST"])
def api_enrich_item(item_id):
    """
    Full per-item enrichment pipeline (admin-UI facing).
    Runs OMDB + Wikidata (existing), then TMDB metadata + India OTT discovery.
    Normalises ratings and computes weighted_score.
    Requires TMDB_API_KEY (+ optionally OMDB_API_KEY) in environment.
    """
    from datetime import datetime, timezone

    library = load_library()
    for item in library:
        if item["id"] != item_id:
            continue

        # ── Existing OMDB + Wikidata flow ────────────────────────────────
        refresh_metadata(item)

        # ── TMDB: resolve tmdb_id if missing ─────────────────────────────
        if TMDB_API_KEY and not item.get("tmdb_id"):
            results = _tmdb_search(item["title"], item.get("type", "Movie"))
            if results:
                best = results[0]
                item["tmdb_id"]  = best["id"]
                if not item.get("imdbID"):
                    item["imdbID"] = _tmdb_external_ids(best["id"], item.get("type", "Movie"))
                t_field = "title" if item.get("type") == "Movie" else "name"
                ot_field = "original_title" if item.get("type") == "Movie" else "original_name"
                if best.get(ot_field) and best[ot_field] != best.get(t_field):
                    item["original_title"] = best[ot_field]

        # ── TMDB: metadata ────────────────────────────────────────────────
        if TMDB_API_KEY and item.get("tmdb_id"):
            detail = _tmdb_detail(item["tmdb_id"], item.get("type", "Movie"))
            if detail:
                if not item.get("genres"):
                    item["genres"] = [g["name"] for g in detail.get("genres", [])]
                if not item.get("plot") and detail.get("overview"):
                    item["plot"] = detail["overview"]
                if not item.get("runtime"):
                    rt = detail.get("runtime") or (detail.get("episode_run_time") or [None])[0]
                    if rt:
                        item["runtime"] = f"{rt} min"
                poster_path = detail.get("poster_path")
                if poster_path:
                    item["tmdb_poster_url"] = TMDB_IMG + poster_path
                rd = detail.get("release_date") or detail.get("first_air_date", "")
                if rd and not item.get("year"):
                    item["year"] = rd[:4]

        # ── TMDB: India OTT discovery ─────────────────────────────────────
        if TMDB_API_KEY and item.get("tmdb_id"):
            options, jw_link = _tmdb_ott_india(item["tmdb_id"], item.get("type", "Movie"))
            item["streaming_in"] = options
            if jw_link:
                item["justwatch_url"] = jw_link

        # ── Weighted score ────────────────────────────────────────────────
        ws = _compute_weighted_score(item)
        if ws is not None:
            item["weighted_score"] = ws

        item["last_enriched"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        save_library(library)
        return jsonify(item)

    return jsonify({"error": "Item not found"}), 404


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", 8080))
    print(f"\nLocal admin server running at http://{host}:{port}\n")
    app.run(host=host, port=port)
