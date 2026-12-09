"""Persisted stages for model-directed scholar retrieval."""

from contextlib import contextmanager
from pathlib import Path
import json
import re
import sqlite3
from types import SimpleNamespace
from urllib.error import URLError

from citation_screening import HONOR_WEIGHT, identifier
from evidence_followup import (
    follow_identity, institutional_candidates, page_soup, verify_announcement, verify_official_honor,
)
from fetch_citing_works import fetch_candidates, rank_candidate_pool
from run_retrieval import collect_verified_catalog, load_screening_config, open_context


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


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
    def __init__(self, directory, upstream, cache_dir, write_json):
        self.directory = directory
        self.result = directory / "result"
        self.upstream = upstream
        self.cache_dir = cache_dir
        self.write = write_json
        self.run_id = directory.name
        self.state_path = directory / "staged.json"
        self.events_path = self.result / "06_decisions.json"

    @contextmanager
    def exclusive(self):
        # A per-run SQLite lock serializes mutations even across MCP processes.
        lock = sqlite3.connect(self.directory / "stages.sqlite3", timeout=120)
        try:
            lock.execute("BEGIN IMMEDIATE")
            yield
            lock.commit()
        finally:
            lock.close()

    def state(self):
        state = read_json(self.state_path)
        if state is None:
            raise ValueError("run ID is not a staged investigation")
        return state

    def settings(self, state):
        args = SimpleNamespace(
            input_data=read_json(self.result / "input.json"), output_dir=self.result,
            profiles_repo=self.upstream, cache_dir=self.cache_dir,
        )
        # Reload the input settings from the run's frozen copy, including source data.
        args.screening = args.input_data["citation_screening"]
        args.honors = state["seed_honors"]
        args.honor_weight = 0 if state.get("separate_impact_evidence") else HONOR_WEIGHT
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
        state = {
            "separate_impact_evidence": True,
            "seed_honors": settings.honors, "honor_sources": settings.honor_sources,
            "honor_page_limit": settings.honor_page_limit, "reviewed_sources": settings.reviewed_sources,
        }
        self.result.mkdir(parents=True, exist_ok=False)
        self.write(self.result / "input.json", config)
        self.write(self.events_path, [])
        args = self.settings(state)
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
                honors=args.honors, include_pool=True, honor_weight=args.honor_weight,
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
                result = self.query(args, work.openalex_id, work.title, work.abstract,
                                    identity.openalex_id or identity.orcid)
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
                "candidates": [{"work_id": row["openalex_id"], "title": row["title"], "year": row["year"],
                                "venue": row["venue"], "cited_by_count": row["cited_by_count"],
                                "score": row["selection_score"], "reasons": row["selection_reasons"],
                                "abstract_excerpt": (row["abstract"] or "")[:260]}
                               for row in saved["works"]]}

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
        for row in read_json(self.result / "04_selected_works.json")["works"]:
            pool = read_json(self.result / f"pool_{row['openalex_id']}.json")
            results.append(pool["initial_ranking"] if pool else self.query(
                args, row["openalex_id"], row["title"], row["abstract"],
                identity["openalex_id"] or identity["orcid"]
            ))
        self.write(self.result / "05_citing_candidates.json", results)
        self.transition(state, "citation_review")
        return self.citation_view(state)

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
                           "status": row.get("status", "retrieved"),
                           "top_candidates": [{
                               "id": item["citing_work_id"], "title": item["title"],
                               "score": item["screening"]["priority_score"],
                           } for item in row.get("candidates", [])[:3]],
                           "unverified_author_count": len(pending), "review_options": options[:8],
                           "important_scholar_citation_count": len(row.get("important_scholar_citations", [])),
                           "fulltext_handoff_count": len(row.get("fulltext_handoff", []))})
        dynamic_checks = [event for event in events if event.get("action") == "verify_discovered_honor"]
        return {"run_id": self.run_id, "stage": "citation_review", "queues": queues,
                "remaining_discovered_checks": max(0, state["honor_page_limit"] * 2 - len(dynamic_checks)),
                "remaining_source_budget": max(0, state["honor_page_limit"] - len(used)),
                "remaining_check_budget": max(0, state["honor_page_limit"] * 2 - len(attempts))}

    def verify_honor(self, target, author_id, source_id, reason):
        state = self.require("citation_review")
        view = self.citation_view(state)
        queue = next((row for row in view["queues"] if row["target_work_id"] == target), None)
        option = next((a for a in queue["review_options"] if a["author_id"] == author_id), None) if queue else None
        if not view["remaining_check_budget"] or not option or not any(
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
                honor_weight=args.honor_weight,
            )
            row.update(ranking)
            row["discovered_honors"] = updated
            changes.extend(ranking["honor_rank_changes"])
        self.write(self.result / "05_citing_candidates.json", results)
        return changes

    def list_citing_authors(self, target, offset):
        self.require("citation_review")
        rows = read_json(self.result / "05_citing_candidates.json")
        row = next((item for item in rows if item["target_work_id"] == target), None)
        if row is None:
            raise ValueError("choose a target_work_id from search_citing_works")
        works = {work["citing_work_id"]: work for work in row.get("candidates", []) + row.get("outside_budget", [])}
        pending = row.get("authors_needing_review", [])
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

    def verify_discovered_honor(self, target, author_id, url, honor, year, search_query, reason):
        state = self.require("citation_review")
        results = read_json(self.result / "05_citing_candidates.json")
        row = next((item for item in results if item["target_work_id"] == target), None)
        if row is None:
            raise ValueError("choose a target_work_id from search_citing_works")
        pending = row.get("authors_needing_review", [])
        author = next((item["author"] for item in pending
                       if identifier(item["author"].get("id") or item["author"].get("orcid")) == author_id), None)
        if author is None:
            raise ValueError("choose a pending author from list_citing_authors")
        events = read_json(self.events_path, [])
        checks = [event for event in events if event.get("action") == "verify_discovered_honor"]
        if len(checks) >= state["honor_page_limit"] * 2:
            raise ValueError("discovered-source verification budget exhausted")
        if any(event["author_id"] == author_id and event["source_url"] == url for event in checks):
            raise ValueError("this source was already checked for the author")
        args = self.settings(state)
        ctx = open_context(args)
        evidence = []
        outcome = "no_verified_match"
        try:
            evidence = verify_official_honor(ctx, pending, author, url, honor, year)
        except (ctx.http_error, URLError, ValueError, KeyError, TypeError):
            outcome = "source_unavailable"
        if evidence:
            outcome = "verified"
            self.record_honors(args, results, evidence)
        self.log(stage="citing_author_honor", trigger="web_source_selected_by_model",
                 action="verify_discovered_honor", target_work_id=target, author_id=author_id,
                 source_id=url, source_url=url, search_query=search_query, outcome=outcome,
                 proposed_honor=honor, proposed_award_year=year, model_reason=reason, evidence=evidence)
        return {"run_id": self.run_id, "outcome": outcome, "evidence": evidence,
                "review": self.citation_view(state)}

    def finish(self, reason):
        state = self.state()
        if state["stage"] in ("complete", "partial", "identity_needs_review"):
            return state["stage"]
        queues = read_json(self.result / "05_citing_candidates.json", [])
        status = ("identity_needs_review" if state["stage"] == "identity_review" else
                  "complete" if queues and all(row.get("status") != "query_failed" for row in queues)
                  else "partial")
        self.log(stage="finish", trigger=state["stage"], action="finish_scholar_retrieval",
                 outcome=status, model_reason=reason)
        self.transition(state, status)
        return status
