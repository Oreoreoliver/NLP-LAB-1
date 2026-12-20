"""Persisted stages for model-directed scholar retrieval."""

from collections import Counter
from pathlib import Path
import json
import re
from types import SimpleNamespace
from urllib.error import URLError
from uuid import uuid4

from scholar_profile_v2.utils import stable_hash
from scholar_profile_v2.openalex_limits import OpenAlexPause
from investigation import (
    audit_claims, build_leads, investigation_progress, overlaps, priority_reviews, relations, validate_handoff,
)
from claim_scope import selected_proves
from semantic_review import institutional_names, verify_model_judgment
from citation_screening import HONOR_WEIGHT, identifier, load_citation_scoring, honor_category
from evidence_followup import (
    follow_identity, institutional_candidates, normalized, official_host, page_soup,
    inspect_official_honor, institution_domains, preview_honor_source, verify_announcement,
)
from fetch_citing_works import fetch_candidates, rank_candidate_pool
from run_retrieval import collect_verified_catalog, load_screening_config, open_context


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def identity_followup(reason, record, identity_record, pages_left):
    """Report what the model can repair, without opening pages or assigning an honor."""
    actions = {
        "identity_unconfirmed": "Use read_citing_author_source on a linked language version or bilingual "
            "official profile. Prefer the version with the publication name and honor together. Otherwise "
            "submit author_alias, identity_source_ref and judgment.identity_block_ids with the name evidence.",
        "identity_profile_unconfirmed": "Use a same-author institutional profile. Pass identity_source_ref and "
            "select the profile's name and alias or matching ORCID in judgment.identity_block_ids. "
            "If it shows only an unrelated spelling, look for a bilingual profile.",
        "unbound_alias": "Set author_alias to the exact recipient_quote. Cite both names together on a "
            "profile or select both linked language profiles' headings and matching personal email.",
        "ambiguous_identity": "A namesake has the same affiliation. Select a matching ORCID for the recipient.",
        "affiliation_not_in_selected_blocks": "Select the recipient's full institution or ORCID on the roster, "
            "or look for the honor on the author's own institutional profile.",
    }
    if reason not in actions:
        return None
    result = {"source_ref": record["source_ref"], "next_action": actions[reason],
              "remaining_source_pages": pages_left, "language_links": record.get("language_links", [])}
    if identity_record:
        result["identity_source_ref"] = identity_record["source_ref"]
        result["identity_language_links"] = identity_record.get("language_links", [])
        result["identity_heading_ids"] = [b["id"] for b in identity_record["blocks"]
                                          if b["kind"] in {"h1", "h2", "h3"}]
    if pages_left == 0:
        result["next_action"] = ("No new URLs left. Use previously read blocks only or leave unresolved. "
                                 "Check the name, affiliation and judgment.identity_block_ids.")
    return result


def dynamic_honor_coverage(checks):
    return {
        "authors_checked": len({event["author_id"] for event in checks}),
        "authors_verified": len({event["author_id"] for event in checks if event["outcome"] == "verified"}),
        "pages_checked": len(checks),
    }


def honor_source_coverage(checks):
    """Count physical URLs separately from repeated claims on the same document."""
    by_url = {}
    for event in checks:
        source = event.get("source_check") or {}
        address = (source.get("final_url") or event["source_url"]).split("#", 1)[0]
        summary = by_url.setdefault(address, {"official": False, "readable": False})
        summary["official"] |= bool(source.get("official"))
        summary["readable"] |= bool(source.get("readable"))
    reasons = Counter(event["source_check"]["reason"] for event in checks if event.get("source_check"))
    return {"distinct_sources": len(by_url), "official_sources": sum(v["official"] for v in by_url.values()),
            "readable_sources": sum(v["readable"] for v in by_url.values()), "outcomes": dict(reasons)}


PRIORITY_ACTION = (
    "Resolve priority_reviews using verify_citing_author_evidence or document a real unsuccessful "
    "search with record_citing_author_search. Opening a page alone is insufficient. Use existing "
    "sources if no URL budget remains. Authorship overlap affects citation scoring only."
)


def author_view(progress):
    """Keep post-verification overlap statistics out of the model's choice of people."""
    return {key: progress[key] for key in ("priority_reviews", "next_leads",
            "without_verified_evidence", "unsearched_options_by_target") if key in progress}


def author_review_keys(author):
    return {identifier(author.get(key)) for key in ("id", "orcid")} - {""}


def author_screening_coverage(registry, events):
    searched = {event.get("author_id") for event in events
                if event.get("action") in {"verify_discovered_honor", "record_citing_author_search", "read_citing_author_source"}
                and event.get("outcome") != "search_unavailable"}
    verified = {event.get("author_id") for event in events
                if event.get("action") == "verify_discovered_honor" and event.get("outcome") == "verified"}
    authors = registry.get("authors", [])
    viewed = {author_id for event in events if event.get("action") in {"review_citing_author_page", "review_investigation_leads", "review_early_stop"}
              for author_id in event["visible_author_ids"]}
    overview = {(event["target_work_id"], event["order"]) for event in events
                if event.get("action") == "review_citing_author_page" and event["offset"] == 0}
    found = sum(bool(set(row["identifiers"]) & searched) for row in authors)
    confirmed = sum(bool(set(row["identifiers"]) & verified) for row in authors)
    return {"pool_authors": len(authors),
            "openalex_profiles_loaded": sum(bool(row["profiles"]) for row in authors),
            "authors_viewed": sum(bool(set(row["identifiers"]) & viewed) for row in authors),
            "targets_relevance_first_page": sum(order == "relevance" for _, order in overview),
            "targets_academic_first_page": sum(order == "academic_record" for _, order in overview),
            "authors_searched": found, "authors_not_searched": len(authors) - found,
            "authors_verified": confirmed, "authors_searched_unverified": found - confirmed,
            "profile_diagnostics": registry.get("diagnostics", [])}


def honor_source_fallback(author, profiles, honor, year, attempted_urls, awarding_organization):
    """Suggest independent evidence paths using metadata available in this run."""
    name = author["name"].replace('"', " ")
    honor = honor.replace('"', " ")
    claim = f'"{name}" "{honor}"'
    scoped_claim = f"{claim} {year}" if year else claim
    affiliations = list(dict.fromkeys(
        org["display_name"] for org in author.get("institutions") or [] if org.get("display_name")
    ))
    affiliations = list(dict.fromkeys(affiliations + [
        aff["institution"]["display_name"] for profile in profiles for aff in profile.get("affiliations") or []
        if aff.get("institution") and aff["institution"].get("display_name")
    ]))
    try:
        latest_host = official_host(attempted_urls[-1])
    except ValueError:
        latest_host = ""
    other_site = f" -site:{latest_host}" if latest_host else ""
    queries = [
        {"source_type": "institution_news_or_faculty_profile",
         "queries": [f'{claim} "{affiliation}"{other_site}' for affiliation in affiliations[:3]]
         or [f"{claim} faculty official profile{other_site}"]},
        {"source_type": "awarding_body_roster",
         "queries": [f'{scoped_claim} "{awarding_organization}" recipients{other_site}' if awarding_organization
                     else f"{scoped_claim} official recipients list{other_site}"]},
    ]
    if orcid := identifier(author.get("orcid")) or next(
        (identifier(profile["orcid"]) for profile in profiles if profile.get("orcid")), ""
    ):
        queries.append({"source_type": "identity_link", "queries": [f'"{name}" "{orcid}" official profile']})
    return {"attempted_urls": attempted_urls, "search_routes": queries}


def possible_honor_entries(queue, citing_work_ids, award_year):
    """Return works that could cross the selection boundary if this honor is confirmed."""
    ranked = queue.get("candidates", []) + queue.get("outside_budget", [])
    limit = queue.get("requested_limit", 0)
    affected = {
        work["citing_work_id"] for work in ranked
        if work["citing_work_id"] in citing_work_ids
        and not work["screening"]["honor_before_publication"]
        and work["publication_year"] and award_year < work["publication_year"]
    }
    if not affected:
        return []
    predicted = sorted(ranked, key=lambda work: (
        -round(work["screening"]["priority_score"] + (
            HONOR_WEIGHT if work["citing_work_id"] in affected else 0
        ), 6), -(work["cited_by_count"] or 0), work["citing_work_id"],
    ))
    return [
        {"title": work["title"], "rank_before": work["screening"]["rank"], "rank_if_confirmed": rank}
        for rank, work in enumerate(predicted[:limit], 1)
        if work["citing_work_id"] in affected and work["screening"]["rank"] > limit
    ]


class StagedRun:
    def __init__(self, directory, cache_dir, write_json):
        self.directory = directory
        self.result = directory / "result"
        self.cache_dir = cache_dir
        self.write = write_json
        self.run_id = directory.name
        self.state_path = directory / "staged.json"
        self.events_path = self.result / "06_decisions.json"

    def state(self):
        state = read_json(self.state_path)
        if state is None:
            raise ValueError("run ID is not a staged investigation")
        return state

    def settings(self, state):
        args = SimpleNamespace(
            input_data=read_json(self.result / "input.json"), output_dir=self.result,
            cache_dir=self.cache_dir,
        )
        # Reload the input settings from the run's frozen copy, including source data.
        args.screening = args.input_data["citation_screening"]
        args.honors = state["seed_honors"]
        args.honor_weight = 0 if state.get("separate_impact_evidence") else HONOR_WEIGHT
        args.scoring = state.get("citation_scoring")
        args.overlap_aware = state.get("overlap_aware", False)
        args.honor_sources = state["honor_sources"]
        args.honor_page_limit = state["honor_page_limit"]
        args.reviewed_sources = state["reviewed_sources"]
        return args

    def log(self, **event):
        events = read_json(self.events_path, [])
        events.append(event)
        self.write(self.events_path, events)

    def transition(self, state, stage):
        state["stage"] = stage
        self.write(self.state_path, state)
        self.write(self.directory / "status.json", {"status": stage})

    def require(self, stage):
        state = self.state()
        if state["stage"] != stage:
            raise ValueError(f"expected stage {stage}, current stage is {state['stage']}")
        return state

    def start(self, config, input_dir):
        settings = SimpleNamespace(input_data=config)
        load_screening_config(settings, input_dir)
        scoring = load_citation_scoring(settings.screening.get("citation_scoring", {}))
        settings.screening["citation_scoring"] = scoring
        state = {
            "separate_impact_evidence": True, "semantic_review": True, "overlap_aware": True,
            "citation_scoring": scoring,
            "honor_verification_limit": settings.screening.get("honor_verification_limit"),
            "seed_honors": settings.honors, "honor_sources": settings.honor_sources,
            "honor_page_limit": settings.honor_page_limit, "reviewed_sources": settings.reviewed_sources,
        }
        self.result.mkdir(parents=True, exist_ok=False)
        self.write(self.result / "input.json", config)
        self.write(self.events_path, [])
        self.transition(state, "identity_pending")
        return self.resolve()

    def resolve(self):
        state = self.require("identity_pending")
        args = self.settings(state)
        config = args.input_data
        ctx = open_context(args)
        decision = ctx.resolver.resolve(config["name"], ctx.hints_type(**config["hints"]),
                                        ctx.config.max_identity_candidates)
        self.write(self.result / "01_identity.json", decision)
        if decision.requires_review:
            self.write(self.result / "01_identity_initial.json", decision)
        stage = "identity_review" if decision.requires_review or not decision.identity else "identity_confirmed"
        self.transition(state, stage)
        return self.identity_view(decision, stage)

    def identity_view(self, decision, stage):
        candidates = [{
            "candidate_id": row.provider_id, "name": row.display_name, "orcid": row.orcid,
            "affiliations": row.affiliations[:4], "topics": row.concepts[:4],
            "score": row.score, "provider": row.provider,
        } for row in decision.candidates]
        return {
            "run_id": self.run_id, "stage": stage, "reasons": decision.reasons,
            "candidates": candidates if stage == "identity_review" else [],
            "actions": (["homepage_publications", "candidate_orcid", "stop"]
                        if stage == "identity_review" else ["list_representative_candidates"]),
        }

    def check_identity(self, strategy, reason, candidate_id=""):
        state = self.require("identity_review")
        args = self.settings(state)
        ctx = open_context(args)
        initial = ctx.identity_decision(read_json(self.result / "01_identity.json"))
        if strategy == "candidate_orcid":
            candidate = next((item for item in initial.candidates if item.provider_id == candidate_id), None)
            if not candidate or not candidate.orcid:
                raise ValueError("choose a candidate ID with an ORCID from the identity result")
            expected_orcid = ctx.normalize_orcid(candidate.orcid)
        else:
            expected_orcid = None
        events = read_json(self.events_path, [])
        attempts = [event for event in events if event.get("stage") == "identity"]
        if len(attempts) >= 3:
            raise ValueError("identity follow-up budget exhausted")
        if any((e.get("strategy"), e.get("candidate_id", "")) == (strategy, candidate_id) for e in attempts):
            raise ValueError("that identity follow-up was already attempted")
        hints = ctx.hints_type(**args.input_data["hints"])
        decision = follow_identity(initial, hints, args.input_data["name"], ctx.resolver, ctx.openalex,
                                   ctx.http, ctx.config.max_identity_candidates, events, ctx.http_error,
                                   candidate_orcid=expected_orcid)
        events[-1].update({"strategy": strategy, "candidate_id": candidate_id, "model_reason": reason})
        self.write(self.events_path, events)
        self.write(self.result / "01_identity.json", decision)
        stage = "identity_review" if decision.requires_review or not decision.identity else "identity_confirmed"
        self.transition(state, stage)
        return {**self.identity_view(decision, stage), "followup": {
            key: events[-1].get(key) for key in ("outcome", "reason", "lab", "publisher_evidence")
        }}

    def query(self, args, work_id, title, abstract, author_id):
        metadata = {"title": title, "abstract": abstract, "author_id": author_id}
        try:
            result = fetch_candidates(
                work_id, args.input_data["citation_limit"], target_metadata=metadata,
                pool_limit=args.screening["pool_limit"], from_year=args.screening.get("from_year"),
                to_year=args.screening.get("to_year"), work_types=args.screening.get("work_types", ()),
                honors=args.honors, include_pool=True, honor_weight=args.honor_weight, scoring=args.scoring,
            )
            self.write(self.result / f"pool_{work_id}.json", {
                "records": result.pop("candidate_pool"), "target_metadata": metadata,
                "initial_ranking": result,
            })
            return result
        except (URLError, TimeoutError, ValueError, KeyError, TypeError) as error:
            return {"target_work_id": f"https://openalex.org/{work_id}", "target_title": title,
                    "status": "query_failed", "error": type(error).__name__}

    def list_representative_candidates(self):
        state = self.state()
        path = self.result / "representative_candidates.json"
        if state["stage"] == "representative_choice":
            saved = read_json(path)
            return self.shortlist_view(saved, self.settings(state))
        if state["stage"] != "identity_confirmed":
            raise ValueError("confirm the identity before requesting the shortlist")
        args = self.settings(state)
        ctx = open_context(args)
        decision = ctx.identity_decision(read_json(self.result / "01_identity.json"))
        identity, eligible = collect_verified_catalog(args, ctx, decision)
        scored = ctx.score_works(eligible, args.input_data["hints"].get("research_topics", []))
        minimum = args.input_data["min_citation_candidates"]
        coverage = []
        if minimum:
            available = []
            for work in scored:
                # Coverage can span many queries. Keep this run's completed pools on resume.
                pool = read_json(self.result / f"pool_{work.openalex_id}.json")
                result = pool["initial_ranking"] if pool else self.query(
                    args, work.openalex_id, work.title, work.abstract, identity.openalex_id or identity.orcid)
                count = result.get("returned_count")
                meets_minimum = count is not None and count >= minimum
                coverage.append({"work_id": work.openalex_id, "count": count, "eligible": meets_minimum})
                if meets_minimum:
                    available.append(work)
            scored = available
        limit = args.input_data["representative_limit"]
        saved = {"works": scored[:max(limit, 12)], "eligible_count": len(eligible), "coverage": coverage}
        self.write(path, saved)
        self.transition(state, "representative_choice")
        return self.shortlist_view(read_json(path), args)

    def shortlist_view(self, saved, args):
        return {"run_id": self.run_id, "stage": "representative_choice",
                "limit": args.input_data["representative_limit"],
                "research_focus": args.input_data.get("research_focus", ""),
                "eligible_count": saved["eligible_count"], "candidate_coverage": saved["coverage"],
                "selectable_count": self.selectable_count(saved),
                "candidates": [{"work_id": row["openalex_id"], "title": row["title"], "year": row["year"],
                                "venue": row["venue"], "cited_by_count": row["cited_by_count"],
                                "score": row["selection_score"], "reasons": row["selection_reasons"],
                                "abstract_excerpt": (row["abstract"] or "")[:260]}
                               for row in saved["works"]]}

    @staticmethod
    def selectable_count(shortlist):
        checks = shortlist["coverage"]
        return sum(row["eligible"] for row in checks) if checks else shortlist["eligible_count"]

    def select(self, choices):
        state = self.require("representative_choice")
        args = self.settings(state)
        shortlist = read_json(self.result / "representative_candidates.json")
        by_id = {row["openalex_id"]: row for row in shortlist["works"]}
        ids = [choice["work_id"] for choice in choices]
        limit = args.input_data["representative_limit"]
        if not 1 <= len(ids) <= limit or len(set(ids)) != len(ids) or not set(ids) <= by_id.keys():
            raise ValueError("choose distinct work IDs from the shortlist within the requested limit")
        chosen = [{**by_id[item["work_id"]], "model_selection_reason": item["reason"]} for item in choices]
        self.write(self.result / "04_selected_works.json", {
            "works": chosen, "requested_limit": limit, "eligible_count": shortlist["eligible_count"],
            "eligible_after_candidate_minimum": self.selectable_count(shortlist),
            "candidate_coverage": shortlist["coverage"],
        })
        self.log(stage="representative_selection", action="select_representatives", outcome="selected",
                 trigger="verified_shortlist_available", choices=choices,
                 research_focus=args.input_data.get("research_focus", ""))
        self.transition(state, "representatives_selected")
        return {"run_id": self.run_id, "stage": "representatives_selected", "selected_work_ids": ids}

    def search(self):
        state = self.state()
        if state["stage"] == "citation_review":
            return self.citation_view(state)
        if state["stage"] != "representatives_selected":
            raise ValueError("select representative works before searching citations")
        args = self.settings(state)
        identity = read_json(self.result / "01_identity.json")["identity"]
        results = []
        args.screening["pool_limit"] = args.screening.get("discovery_limit", args.screening.get("pool_limit", 40))
        for row in read_json(self.result / "04_selected_works.json")["works"]:
            pool = read_json(self.result / f"pool_{row['openalex_id']}.json")
            previous = pool["initial_ranking"] if pool else {}
            if previous and previous.get("pool_count", 0) >= min(
                    previous.get("matched_count", 0), args.screening["pool_limit"]):
                results.append(previous)
                continue
            expanded = self.query(args, row["openalex_id"], row["title"], row["abstract"],
                                  identity["openalex_id"] or identity["orcid"])
            if previous and expanded.get("status") == "query_failed":
                self.log(stage="citation_search", action="expand_pool", outcome="failed",
                         target_work_id=previous["target_work_id"], error=expanded["error"])
                expanded = previous
            results.append(expanded)
        self.write(self.result / "05_citing_candidates.json", results)
        if args.scoring:
            self.build_author_registry(args, results)
            works = read_json(self.result / "04_selected_works.json")["works"]
            flags = relations(works, results, identity)
            self.write(self.result / "11_citation_relations.json", flags)
            if args.overlap_aware and args.honors:
                self.record_honors(args, results, [])
            registry = read_json(self.result / "07_author_screening.json")
            self.write(self.result / "09_author_investigation.json", {
                "overlap_bonus_excluded": args.overlap_aware,
                "source_limit": state.get("honor_verification_limit"),
                "leads": list(build_leads(registry, flags)), "plans": [], "stop_reason": None})
            self.write(self.result / "10_identity_evidence.json", [])
        self.transition(state, "citation_review")
        return self.citation_view(state)


    def build_author_registry(self, args, results):
        by_orcid = {}
        by_id = {}
        associations = []
        for queue in results:
            for entry in queue.get("authors_needing_review", []):
                author = entry["author"]
                author_id, orcid = identifier(author.get("id")), identifier(author.get("orcid"))
                if author_id and orcid:
                    by_id.setdefault(author_id, set()).add(orcid)
                associations.append((queue["target_work_id"], entry, author_id, orcid))
        profiles = {}
        diagnostics = []
        ids = sorted(key for key in by_id.keys() | {row[2] for row in associations}
                     if re.fullmatch(r"a[0-9]+", key))
        if ids:
            ctx = open_context(args)
            batches = self.directory / "author_batches"
            batches.mkdir(exist_ok=True)
            fields = "id,display_name,orcid,works_count,cited_by_count,summary_stats,affiliations"
            progress = {"total_ids": len(ids), "total_batches": (len(ids) + 99) // 100,
                        "completed_batches": 0, "profiles_loaded": 0, "failed_batches": 0}
            progress_file = self.directory / "author_progress.json"
            self.write(progress_file, progress)
            for start in range(0, len(ids), 100):
                batch = ids[start:start + 100]
                try:
                    query = {"filter": "ids.openalex:" + "|".join(batch),
                             "per_page": len(batch), "select": fields}
                    checkpoint = batches / (stable_hash(query) + ".json")
                    rows = read_json(checkpoint)
                    if rows is None:
                        data = ctx.http.get_json(f"{ctx.openalex.BASE_URL}/authors",
                                                 params=ctx.openalex._params(query))
                        rows = data["results"]
                        if not isinstance(rows, list) or any(identifier(p["id"]) not in batch for p in rows):
                            raise ValueError("invalid author batch")
                        self.write(checkpoint, rows)
                    for profile in rows:
                        key = identifier(profile["id"])
                        profiles[key] = profile
                        if orcid := identifier(profile.get("orcid")):
                            by_id.setdefault(key, set()).add(orcid)
                    progress["completed_batches"] += 1
                    progress["profiles_loaded"] = len(profiles)
                except OpenAlexPause:
                    raise
                except (ctx.http_error, URLError, ValueError, KeyError, TypeError) as error:
                    diagnostics.append({"start": start, "requested": len(batch), "error": type(error).__name__})
                    progress["failed_batches"] += 1
                self.write(progress_file, progress)
        for target, entry, author_id, orcid in associations:
            author = entry["author"]
            known = by_id.get(author_id, set())
            key = next(iter(known)) if len(known) == 1 else author_id or orcid
            if not author_id:
                key = orcid
            report = by_orcid.setdefault(key, {"name": author["name"], "identifiers": [], "profiles": [],
                                              "targets": {}, "identity_conflict": False})
            report["identity_conflict"] |= len(known) > 1
            report["identifiers"] = sorted(set(report["identifiers"]) | author_review_keys(author) | {key})
            if author_id in profiles and profiles[author_id] not in report["profiles"]:
                report["profiles"].append(profiles[author_id])
            link = report["targets"].setdefault(target, {"author_ids": [], "citing_work_ids": [], "max_relevance": 0.})
            link["author_ids"] = sorted(set(link["author_ids"]) | {author_id or orcid})
            link["citing_work_ids"] = sorted(set(link["citing_work_ids"]) | set(entry["citing_work_ids"]))
            link["max_relevance"] = max(link["max_relevance"], entry["max_relevance"])
        self.write(self.result / "07_author_screening.json",
                   {"authors": list(by_orcid.values()), "diagnostics": diagnostics})

    def citation_view(self, state):
        events = read_json(self.events_path, [])
        attempts = [e for e in events if e.get("stage") == "citing_author_honor"]
        attempts = [event for event in attempts if event.get("action") != "verify_discovered_honor"]
        used = {e["source_id"] for e in attempts}
        queues = []
        for row in read_json(self.result / "05_citing_candidates.json"):
            pending = row.get("authors_needing_review", [])
            target = row["target_work_id"]
            review = {}
            for i, source in enumerate(state["honor_sources"], 1):
                source_id = f"announcement-{i}"
                if source_id not in used and len(used) >= state["honor_page_limit"]:
                    continue
                for matches in institutional_candidates(pending, source["institution_id"]).values():
                    for match in matches:
                        author = match["author"]
                        key = identifier(author.get("id") or author.get("orcid"))
                        if not key or any(e["target_work_id"] == target and e["author_id"] == key
                                          and e["source_id"] == source_id for e in attempts):
                            continue
                        item = review.setdefault(key, {
                            "author_id": key, "name": author["name"], "institutions": [
                                org.get("display_name") for org in author.get("institutions", [])
                            ], "citing_work_ids": match["citing_work_ids"],
                            "max_relevance": match["max_relevance"], "sources": [],
                        })
                        item["sources"].append({"source_id": source_id, "honor": source["honor"],
                                                "award_year": source["award_year"],
                                                "institution_id": source["institution_id"],
                                                "possible_entries_if_confirmed": (
                                                    [] if state.get("separate_impact_evidence") else possible_honor_entries(
                                                        row, match["citing_work_ids"], source["award_year"]))})
            options = sorted(review.values(), key=lambda a: (
                -max(len(s["possible_entries_if_confirmed"]) for s in a["sources"]),
                -len(a["citing_work_ids"]), -a["max_relevance"], a["author_id"]
            ))
            queues.append({"target_work_id": target, "title": row["target_title"],
                           "candidate_count": row.get("returned_count", 0),
                           "unique_count": row.get("unique_count"),
                           "pool_count": row.get("pool_count"),
                           "status": row.get("status", "retrieved"),
                           "top_candidates": [{
                               "id": item["citing_work_id"], "title": item["title"],
                               "score": item["screening"]["priority_score"],
                           } for item in row.get("candidates", [])[:3]],
                           "unverified_author_count": len(pending), "review_options": options[:8],
                           "important_scholar_citation_count": len(row.get("important_scholar_citations", [])),
                           "fulltext_handoff_count": len(row.get("fulltext_handoff", []))})
        dynamic_checks = [event for event in events if event.get("action") == "verify_discovered_honor"]
        limit = state.get("honor_verification_limit")
        sources = honor_source_coverage(dynamic_checks)
        used_urls = self.used_sources(events)
        registry = read_json(self.result / "07_author_screening.json", {})
        return {"run_id": self.run_id, "stage": "citation_review", "queues": queues,
                "priority_reviews": priority_reviews(registry, events),
                "remaining_discovered_checks": None if limit is None else max(0, limit - len(used_urls)),
                "dynamic_honor_coverage": dynamic_honor_coverage(dynamic_checks),
                "honor_sources": sources,
                "author_screening": author_screening_coverage(registry, events),
                **({"remaining_source_budget": max(0, state["honor_page_limit"] - len(used)),
                    "remaining_check_budget": max(0, state["honor_page_limit"] * 2 - len(attempts))}
                   if state["honor_sources"] else {})}

    def verify_honor(self, target, author_id, source_id, reason):
        state = self.require("citation_review")
        view = self.citation_view(state)
        queue = next((row for row in view["queues"] if row["target_work_id"] == target), None)
        option = next((a for a in queue["review_options"] if a["author_id"] == author_id), None) if queue else None
        if not view.get("remaining_check_budget") or not option or not any(
            source["source_id"] == source_id for source in option["sources"]
        ):
            raise ValueError("choose an untried author and source from the citation review response")
        source = state["honor_sources"][int(source_id.rsplit("-", 1)[1]) - 1]
        args = self.settings(state)
        ctx = open_context(args)
        results_path = self.result / "05_citing_candidates.json"
        results = read_json(results_path)
        row = next(item for item in results if item["target_work_id"] == target)
        pending = institutional_candidates(row["authors_needing_review"], source["institution_id"])
        outcome = "no_verified_match"
        evidence = []
        try:
            page = page_soup(ctx.http, source["url"])
            evidence = [item for item in verify_announcement(page, source, pending)
                        if identifier(item.get("openalex_id") or item.get("orcid")) == author_id]
        except (ctx.http_error, ValueError):
            outcome = "source_unavailable"
        changes = []
        if evidence:
            outcome = "verified"
            changes = self.record_honors(args, results, evidence)
        self.log(stage="citing_author_honor", trigger="model_selected_author_from_initial_ranking",
                 action="verify_citing_author", outcome=outcome, target_work_id=target,
                 author_id=author_id, source_id=source_id, source_url=source["url"], model_reason=reason,
                 evidence=evidence, changes=changes)
        return {"run_id": self.run_id, "outcome": outcome, "target_work_id": target,
                "evidence": evidence, "changes": changes, "review": self.citation_view(state)}

    def record_honors(self, args, results, evidence):
        changes = []
        excluded = {}
        if getattr(args, "overlap_aware", False):
            for r in read_json(self.result / "11_citation_relations.json"):
                if overlaps(r):
                    excluded.setdefault(r["target_work_id"], set()).add(r["citing_work_id"])
        for row in results:
            target = row["target_work_id"].rsplit("/", 1)[-1]
            pool = read_json(self.result / f"pool_{target}.json")
            if not pool:
                continue
            existing = row.get("discovered_honors", [])
            updated = existing + [item for item in evidence if item not in existing]
            ranking = rank_candidate_pool(
                pool["records"], pool["target_metadata"], [*args.honors, *updated],
                row["requested_limit"], previous=row["candidates"] + row["outside_budget"],
                honor_weight=args.honor_weight, scoring=args.scoring,
                overlapping_ids=excluded.get(row["target_work_id"], ()),
            )
            row.update(ranking)
            row["discovered_honors"] = updated
            changes.extend(ranking["honor_rank_changes"])
        self.write(self.result / "05_citing_candidates.json", results)
        return changes

    def list_citing_authors(self, target, offset, order="relevance"):
        self.require("citation_review")
        rows = read_json(self.result / "05_citing_candidates.json")
        row = next((item for item in rows if item["target_work_id"] == target), None)
        if row is None:
            raise ValueError("choose a target_work_id from search_citing_works")
        works = {work["citing_work_id"]: work for work in row.get("candidates", []) + row.get("outside_budget", [])}
        pending = row.get("authors_needing_review", [])
        registry = read_json(self.result / "07_author_screening.json", {})
        events = read_json(self.events_path, [])
        reviews = {event.get("author_id"): event.get("outcome") for event in events
                   if event.get("action") in {"record_citing_author_search", "verify_discovered_honor"}}
        if registry:
            rows = [item for item in registry["authors"] if target in item["targets"]]
            def priority(item):
                link = item["targets"][target]
                max_h_index = max((p.get("summary_stats", {}).get("h_index") or 0
                                   for p in item["profiles"]), default=0)
                relevance = -link["max_relevance"]
                frequency = -len(link["citing_work_ids"])
                metrics = -max_h_index
                return ((metrics, relevance, frequency, item["name"]) if order == "academic_record"
                        else (relevance, frequency, metrics, item["name"]))

            rows.sort(key=priority)
            page = []
            for item in rows[offset:offset + 12]:
                link = item["targets"][target]
                aliases = link["author_ids"]
                papers = [works[key] for key in link["citing_work_ids"] if key in works]
                institutions = {org.get("id"): org.get("display_name") for paper in papers
                                for author in paper["authors"] if author_review_keys(author) & set(aliases)
                                for org in author.get("institutions", [])}
                statuses = [reviews[key] for key in item["identifiers"] if key in reviews]
                identity_keys = set(item["identifiers"])
                verified = [{"honor": evidence["honor"], "award_year": evidence["award_year"],
                             "source_url": evidence["source_url"]}
                            for event in events if event.get("author_id") in identity_keys
                            for evidence in event.get("evidence", [])]
                page.append({
                    "author_ids": aliases, "name": item["name"], "publication_institutions": list(institutions.values()),
                    "openalex_profiles": [{
                        "id": p["id"], "orcid": p.get("orcid"), "h_index": p.get("summary_stats", {}).get("h_index"),
                        "works_count": p.get("works_count"), "cited_by_count": p.get("cited_by_count"),
                        "historical_institutions": [aff["institution"]["display_name"] for aff in p.get("affiliations") or []
                                                    if aff.get("institution")],
                    } for p in item["profiles"]],
                    "identity_conflict": item["identity_conflict"], "max_relevance": link["max_relevance"],
                    "review_status": "verified" if verified else statuses[-1] if statuses else "not_searched",
                    "verified_honors": verified,
                    "citing_works": [{
                        "work_id": paper["citing_work_id"], "title": paper["title"], "year": paper["publication_year"],
                        "rank": paper["screening"]["rank"], "relevance": paper["screening"]["relevance"],
                    } for paper in papers],
                })
            if page and not any(event.get("action") == "review_citing_author_page"
                                and event["target_work_id"] == target and event["order"] == order
                                and event["offset"] == offset for event in events):
                self.log(stage="author_screening", action="review_citing_author_page", outcome="viewed",
                         target_work_id=target, order=order, offset=offset,
                         visible_author_ids=sorted({key for item in page for key in item["author_ids"]}))
            return {"target_work_id": target, "total": len(rows), "order": order, "authors": page,
                    "next_offset": offset + 12 if offset + 12 < len(rows) else None}
        return {
            "target_work_id": target, "total": len(pending),
            "next_offset": offset + 12 if offset + 12 < len(pending) else None,
            "authors": [{
                "author_id": identifier(entry["author"].get("id") or entry["author"].get("orcid")),
                "name": entry["author"]["name"], "institutions": entry["author"].get("institutions", []),
                "orcid": entry["author"].get("orcid"), "max_relevance": entry["max_relevance"],
                "citing_works": [{
                    "work_id": key, "title": works[key]["title"], "year": works[key]["publication_year"],
                    "rank": works[key]["screening"]["rank"], "relevance": works[key]["screening"]["relevance"],
                } for key in entry["citing_work_ids"] if key in works],
            } for entry in pending[offset:offset + 12]],
        }

    @staticmethod
    def used_sources(events):
        return {event["source_url"].split("#")[0] for event in events
                if event.get("action") in {"read_citing_author_source", "verify_discovered_honor"}}

    def investigation_leads(self, offset=0):
        state = self.require("citation_review")
        data = read_json(self.result / "09_author_investigation.json")
        events = read_json(self.events_path, [])
        limit = state.get("honor_verification_limit")
        page = data["leads"][offset:offset + 24]
        registry = read_json(self.result / "07_author_screening.json")
        searches = {e["author_id"] for e in events if e.get("action") in {
            "read_citing_author_source", "verify_discovered_honor", "record_citing_author_search"}
            and e["outcome"] != "search_unavailable"}
        covered = set()
        reviewed = set()
        for row in registry["authors"]:
            if searches.intersection(row["identifiers"]):
                covered.update(row["targets"])
                reviewed.update(row["identifiers"])
        progress = {}
        if offset == 0:
            progress = investigation_progress(registry, read_json(self.result / "11_citation_relations.json"),
                                              read_json(self.result / "05_citing_candidates.json"), events)
        visible = [p["author_id"] for p in page + progress.get("next_leads", []) + progress.get("priority_reviews", [])]
        self.log(stage="author_screening", action="review_investigation_leads", outcome="viewed",
                 offset=offset, visible_author_ids=list(dict.fromkeys(visible)),
                 evidence_gaps=progress.get("without_verified_evidence"))
        leads = [{k: v for k, v in p.items() if k not in {"papers_without_detected_overlap", "nonoverlap_targets"}}
                 for p in page]
        return {**author_view(progress), "leads": [dict(p, searched=p["author_id"] in reviewed) for p in leads],
                "next_offset": offset + len(page) if offset + len(page) < len(data["leads"]) else None,
                "targets_without_search": sorted({t for row in registry["authors"] for t in row["targets"]} - covered),
                "source_pages_left": None if limit is None else max(0, limit - len(self.used_sources(events))),
                "coverage": author_screening_coverage(registry, read_json(self.events_path))}

    def author_review_overview(self):
        self.require("citation_review")
        rows = read_json(self.result / "05_citing_candidates.json")
        targets = []
        for row in rows:
            if row.get("status") == "query_failed":
                continue
            target = row["target_work_id"]
            leads = {}
            for order in ("relevance", "academic_record"):
                page = self.list_citing_authors(target, 0, order)
                for rank, author in enumerate(page["authors"], 1):
                    aliases = author.get("author_ids") or [author["author_id"]]
                    lead = leads.setdefault(aliases[0], {
                        "author_id": aliases[0], "name": author["name"],
                        "institutions": author.get("publication_institutions", []),
                        "h_index": max((profile.get("h_index") or 0 for profile in author.get("openalex_profiles", [])),
                                       default=0) or None,
                        "max_relevance": author["max_relevance"], "citing_works": len(author["citing_works"]),
                        "review_status": author.get("review_status", "not_searched"),
                    })
                    lead[order + "_rank"] = rank
            targets.append({"target_work_id": target, "title": row["target_title"], "leads": list(leads.values())})
        return {"run_id": self.run_id, "targets": targets}

    def record_author_search(self, target, author_id, query, outcome, reason):
        self.require("citation_review")
        registry = read_json(self.result / "07_author_screening.json", {})
        if not any(target in row["targets"] and author_id in row["targets"][target]["author_ids"]
                   for row in registry.get("authors", [])):
            raise ValueError("choose a pool author from list_citing_authors")
        self.log(stage="citing_author_search", action="record_citing_author_search",
                 outcome=outcome, target_work_id=target, author_id=author_id,
                 search_query=query, model_reason=reason)
        return {"run_id": self.run_id, "outcome": outcome,
                "author_screening": author_screening_coverage(registry, read_json(self.events_path, []))}

    def plan_author_search(self, target, author_id, reason=""):
        state = self.require("citation_review")
        pool = read_json(self.result / f"pool_{target.rsplit('/', 1)[-1]}.json", {})
        authors = pool.get("initial_ranking", {}).get("authors_needing_review", [])
        author = next((entry["author"] for entry in authors if author_id in author_review_keys(entry["author"])), None)
        if author is None:
            raise ValueError("choose an author from the original citation pool")
        ctx = open_context(self.settings(state))
        registry = read_json(self.result / "07_author_screening.json", {})
        item = next((r for r in registry.get("authors", []) if author_id in r["identifiers"]), {})
        history = [a for p in item.get("profiles", []) for a in p.get("affiliations") or [] if a.get("institution")]
        history.sort(key=lambda a: max(a.get("years") or [0]), reverse=True)
        affiliations = list(institution_domains(ctx, author, [{"affiliations": history[:3]}]))
        name = author["name"].replace('"', " ")
        identity = f'"{name}"'
        domains = list(dict.fromkeys(domain for _, _, domain in affiliations))
        plan = {"author_id": author_id, "name": author["name"], "orcid": author.get("orcid"),
                "target_work_id": target, "model_reason": reason, "institution_domains": domains,
                "identity_conflict": item.get("identity_conflict"),
                "institutions": [a["institution"].get("display_name") for a in history[:3]],
                "publication_names": list(dict.fromkeys(a.get("raw_author_name") for w in pool.get("records", [])
                    for a in w["authors"] if author_id in author_review_keys(a) and a.get("raw_author_name")))[:6],
                "identity_queries": [f"{identity} site:{domain} faculty" for domain in domains]
                or [f"{identity} faculty official profile"],
                "award_queries": [f'{identity} site:{domain} (fellow OR award OR 获奖)' for domain in domains]
                or [f'{identity} (fellow OR award) official school news']}

        path = self.result / "09_author_investigation.json"
        data = read_json(path, {"plans": []})
        data["plans"].append(plan)
        self.write(path, data)
        return plan

    def read_author_source(self, target, author_id, url, search_query, publishing_organization="",
                           awarding_organization="", official_linking_url=""):
        state = self.require("citation_review")
        target = f"https://openalex.org/{target.rsplit('/', 1)[-1]}"
        pool = read_json(self.result / f"pool_{target.rsplit('/', 1)[-1]}.json", {})
        authors = pool.get("initial_ranking", {}).get("authors_needing_review", [])
        author = next((entry["author"] for entry in authors if author_id in author_review_keys(entry["author"])), None)
        if author is None:
            raise ValueError("choose an author from the original citation pool")
        path = self.result / "08_citing_source_reads.json"
        reads = read_json(path, [])
        inputs = {"publishing_organization": publishing_organization, "awarding_organization": awarding_organization,
                  "official_linking_url": official_linking_url}
        limit = state.get("honor_verification_limit")
        events = read_json(self.events_path, [])
        used = self.used_sources(events)
        for prior in reads:
            if (prior["target_work_id"], prior["author_id"], prior["source_url"], prior["inputs"]) == (target, author_id, url, inputs):
                if state.get("semantic_review") and limit is not None:
                    return {**prior, "remaining_source_pages": max(0, limit - len(used))}
                return prior
        if limit is not None and url.split("#")[0] not in used and len(used) >= limit:
            raise ValueError("configured honor_verification_limit exhausted")
        registry = read_json(self.result / "07_author_screening.json", {})
        profile = next((item for item in registry.get("authors", []) if author_id in item["identifiers"]), {})
        if limit is not None and url.split("#")[0] not in used and registry:
            # Reserve the last available first reads for recurrent authors. Re-reading a known
            # URL, including a roster shared across several people, remains free.
            pending = [p for p in priority_reviews(registry, events)
                       if p["status"] == "needs_search"]
            if len(pending) >= limit - len(used) and not any(
                    p["author_id"] in profile.get("identifiers", []) for p in pending):
                return {"run_id": self.run_id, "status": "review_needed", "reason": "reserved_for_priority_reviews",
                        "readable": False, "blocks": [], "source_pages_left": limit - len(used),
                        "priority_reviews": pending,
                        "next_action": PRIORITY_ACTION}
        ctx = open_context(self.settings(state))
        audit = preview_honor_source(ctx, author, url, profiles=profile.get("profiles", []), **inputs)
        status = audit["reason"]
        if status == "publisher_unconfirmed":
            next_action = "find_publisher_or_official_link"
        elif audit.get("readable"):
            next_action = "select_original_evidence_or_find_identity_profile"
        else:
            next_action = "search_another_independent_official_source"
        if state.get("semantic_review"):
            audit["author_anchors"] = {
                "name": author["name"], "raw_author_name": author.get("raw_author_name"),
                "orcid": author.get("orcid"),
                "institutions": sorted(institutional_names(author, profile.get("profiles", []))),
                "identity_conflict": profile.get("identity_conflict", False),
            }
            audit["remaining_source_pages"] = None if limit is None else max(0, limit - len(used | {url.split("#")[0]}))
        record = {"source_ref": uuid4().hex, "target_work_id": target, "author_id": author_id, "name": author["name"],
                  "source_url": url, "search_query": search_query, "inputs": inputs, "next_action": next_action, **audit}
        self.write(path, [*reads, record])
        self.log(stage="citing_author_search", action="read_citing_author_source", outcome=status,
                 target_work_id=target, author_id=author_id, source_ref=record["source_ref"],
                 source_url=url, search_query=search_query,
                 source_check={key: value for key, value in audit.items() if key != "blocks"})
        return record

    def verify_author_evidence(self, source_ref, block_ids, honor, year, reason,
                               identity_source_ref="", author_alias="", judgment=None):
        state = self.require("citation_review")
        if state.get("semantic_review") and not judgment:
            raise ValueError("new runs require a structured model judgment")
        reads = read_json(self.result / "08_citing_source_reads.json", [])
        selected = next((r for r in reads if r["source_ref"] == source_ref), None)
        if not selected or not selected["readable"]:
            raise ValueError("read a usable official document before selecting evidence")
        blocks = {block["id"]: block["text"] for block in selected["blocks"]}
        if not block_ids or not set(block_ids) <= blocks.keys():
            raise ValueError("choose original block IDs returned by read_citing_author_source")
        identity_url = ""
        identity = None
        if identity_source_ref:
            identity = next((r for r in reads if r["source_ref"] == identity_source_ref), None)
            if not identity or identity["author_id"] != selected["author_id"] or not identity["readable"]:
                raise ValueError("use a readable identity source for the same author")
            identity_url = identity["final_url"]
        return self.verify_discovered_honor(
            selected["target_work_id"], selected["author_id"], selected["source_url"], honor, year,
            selected["search_query"], reason, **selected["inputs"], author_alias=author_alias,
            identity_source_url=identity_url, selected_blocks=[blocks[block] for block in block_ids],
            source_ref=source_ref, expected_digest=selected["digest"], selected_block_ids=block_ids,
            judgment=judgment, record=selected, identity_record=identity,
        )

    def verify_discovered_honor(self, target, author_id, url, honor, year, search_query, reason,
                                awarding_organization="", award_date=None, publishing_organization="",
                                official_linking_url="", author_alias="", identity_source_url="",
                                selected_blocks=(), source_ref="", expected_digest="", selected_block_ids=(),
                                judgment=None, record=None, identity_record=None):
        state = self.require("citation_review")
        if state.get("semantic_review") and not (record and source_ref and judgment):
            raise ValueError("submit a model judgment with verify_citing_author_evidence after reading the page")
        results = read_json(self.result / "05_citing_candidates.json")
        row = next((item for item in results if item["target_work_id"] == target), None)
        if row is None:
            raise ValueError("choose a target_work_id from search_citing_works")
        # Use the original eligible authors rather than the pending queue, which shrinks after verification.
        pool = read_json(self.result / f"pool_{target.rsplit('/', 1)[-1]}.json", {})
        reviewable = pool.get("initial_ranking", row).get("authors_needing_review", [])
        author = next((item["author"] for item in reviewable if author_id in author_review_keys(item["author"])), None)
        if author is None:
            raise ValueError("choose an author from the original citation pool")
        events = read_json(self.events_path, [])
        checks = [event for event in events if event.get("action") == "verify_discovered_honor"]
        limit = state.get("honor_verification_limit")
        prior_sources = {(event.get("source_check", {}).get("final_url") or event["source_url"]).split("#", 1)[0]
                         for event in checks}
        known_submissions = {event["source_url"].split("#", 1)[0] for event in checks}
        new_source = url.split("#", 1)[0] not in (known_submissions | prior_sources)
        used = self.used_sources(events)
        if limit is not None and url.split("#")[0] not in used and len(used) >= limit:
            raise ValueError("configured honor_verification_limit exhausted")
        if any(event["author_id"] in author_review_keys(author) and event["source_url"] == url
               and normalized(event["proposed_honor"]) == normalized(honor)
               and event["proposed_award_year"] == year
               and event.get("identity_source_url", "") == identity_source_url
               and event.get("author_alias", "") == author_alias
               and event.get("source_ref", "") == source_ref
               and event.get("selected_block_ids", []) == list(selected_block_ids)
               and event.get("model_judgment") == judgment
               for event in checks):
            raise ValueError("this source and claim were already checked for the author")
        args = self.settings(state)
        ctx = open_context(args)
        registry = read_json(self.result / "07_author_screening.json", {})
        profile = next((item for item in registry.get("authors", []) if author_id in item["identifiers"]), {})
        profiles = profile.get("profiles", [])
        inspection = {"reason": "identity_conflict", "evidence": [], "official": False, "readable": False}
        if judgment is not None:
            inspection = verify_model_judgment(
                ctx, author, profile, reviewable, record, selected_block_ids, judgment, honor, year,
                identity_record=identity_record, author_alias=author_alias,
            )
        elif not profile.get("identity_conflict"):
            inspection = inspect_official_honor(
                ctx, reviewable, author, url, honor, year, profiles=profiles,
                awarding_organization=awarding_organization, award_date=award_date,
                publishing_organization=publishing_organization, official_linking_url=official_linking_url,
                author_alias=author_alias, identity_source_url=identity_source_url,
            )
        evidence = inspection.pop("evidence")
        if judgment is None and expected_digest and inspection.get("digest") != expected_digest:
            inspection["reason"] = "document_changed"
            evidence = []
        if judgment is None and evidence and selected_blocks:
            excerpts = [text for item in evidence for text in item.get("source_excerpts", [])]
            if not selected_proves(selected_blocks, excerpts, normalized):
                inspection["reason"] = "selected_blocks_not_supporting_claim"
                evidence = []
        outcome = "source_unavailable" if inspection["reason"] in {
            "http_error", "empty_document", "pdf_preview_without_document", "redirect_not_evidence",
            "pdf_has_no_readable_text", "invalid_pdf", "unsupported_document",
        } else "no_verified_match"
        failure = ({"error_type": inspection.get("error_type"), "http_status": inspection.get("http_status")}
                   if outcome == "source_unavailable" else None)
        changes = []
        fallback = None
        if evidence:
            outcome = "verified"
            if judgment is None:
                for item in evidence:
                    item["honor_category"] = honor_category(item["honor"])
            changes = self.record_honors(args, results, evidence)
        elif judgment is not None:
            pages_left = None if limit is None else max(0, limit - len(used))
            fallback = identity_followup(inspection["reason"], record, identity_record, pages_left)
            fallback = fallback or {"next_action": {
                "recipient_quote_not_found": "Copy the person's exact name from one selected block.",
                "honor_quote_not_found": "Copy a literal award phrase from a selected block. Keep the normalized title separate.",
                "year_not_in_selected_blocks": "Select the dated block or send null when no award year is established.",
                "identity_conflict": "Do not assign this claim. Seek disambiguating evidence.",
                "model_contradicted": "Do not score this claim.",
            }.get(inspection["reason"], "Find independent evidence or leave this author unresolved.")}
        elif not profile.get("identity_conflict") and (limit is None or len(prior_sources) + new_source < limit):
            aliases = set(profile.get("identifiers", [])) | {author_id}
            tried = [event["source_url"] for event in checks if event["author_id"] in aliases]
            fallback = honor_source_fallback(author, profiles, honor, year, [*tried, url], awarding_organization)
        self.log(stage="citing_author_honor", trigger="web_source_selected_by_model",
                 action="verify_discovered_honor", target_work_id=target, author_id=author_id,
                 source_id=url, source_url=url, search_query=search_query, outcome=outcome,
                 proposed_honor=honor, proposed_award_year=year,
                 proposed_awarding_organization=awarding_organization, proposed_award_date=award_date,
                 publishing_organization=publishing_organization, official_linking_url=official_linking_url,
                 author_alias=author_alias, identity_source_url=identity_source_url, source_check=inspection,
                 source_ref=source_ref, selected_block_ids=list(selected_block_ids),
                 model_reason=reason, model_judgment=judgment, evidence=evidence, changes=changes,
                 failure=failure, fallback=fallback)
        self.write(self.result / "10_identity_evidence.json", audit_claims(read_json(self.events_path)))
        review = self.citation_view(state)
        if source_ref:
            review = {key: review[key] for key in ("author_screening", "dynamic_honor_coverage", "honor_sources")}
        return {"run_id": self.run_id, "outcome": outcome, "evidence": evidence, "failure": failure,
                "source_check": inspection, "fallback": fallback, "review": review}

    def finish(self, reason, stop_basis="auto"):
        state = self.state()
        if state["stage"] in ("complete", "partial", "identity_needs_review"):
            return state["stage"]
        queues = read_json(self.result / "05_citing_candidates.json", [])
        status = ("identity_needs_review" if state["stage"] == "identity_review" else
                  "complete" if queues and all(row.get("status") != "query_failed" for row in queues)
                  else "partial")
        path = self.result / "09_author_investigation.json"
        data = read_json(path)
        if data:
            events = read_json(self.events_path, [])
            used = len(self.used_sources(events))
            data.update(stop_reason=reason, source_pages_used=used)
            if status == "complete":
                progress = investigation_progress(read_json(self.result / "07_author_screening.json"),
                                                  read_json(self.result / "11_citation_relations.json"), queues, events)
                limit = state.get("honor_verification_limit")
                left = None if limit is None else max(0, limit - used)
                priority = progress["priority_reviews"]
                # A read costs budget but does not settle a claim. Unread authors
                # cannot require a new page once the user budget has been spent.
                pending = any(left != 0 or p["status"] == "needs_judgment" for p in priority)
                reviewed = bool(events and events[-1].get("action") == "review_early_stop")
                review_other = left and progress["next_leads"] and (not reviewed or stop_basis == "auto")
                if stop_basis != "user_scope" and (pending or review_other):
                    visible = [p["author_id"] for p in priority + progress["next_leads"]]
                    self.log(stage="author_screening", action="review_early_stop", outcome="review_needed",
                             model_reason=reason, source_pages_left=left,
                             visible_author_ids=list(dict.fromkeys(visible)),
                             pending_review_ids=[p["author_id"] for p in priority],
                             evidence_gaps=progress["without_verified_evidence"])
                    action = (PRIORITY_ACTION if pending else
                              "Consider the remaining authors. Continue searching or finish again with an "
                              "explicit stop_basis and a reason grounded in these alternatives.")
                    return {"run_id": self.run_id, "status": "review_needed", "source_pages_left": left,
                            **author_view(progress), "next_action": action}
                data.update(progress=progress, stop_basis=("budget_exhausted" if left == 0 else
                            "no_remaining_leads" if not progress["next_leads"] else stop_basis))
            if status == "complete":
                works = read_json(self.result / "04_selected_works.json")["works"]
                data["validated_handoff_pairs"] = validate_handoff(works, queues)
            self.write(path, data)
        self.log(stage="finish", trigger=state["stage"], action="finish_scholar_retrieval",
                 outcome=status, model_reason=reason)
        self.transition(state, status)
        return status
