(function () {
  "use strict";

  var DATA_GLOBAL = "MODULE4_DASHBOARD_DATA";
  var DEFAULT_DATA_FILE = "data/dashboard-data.js";

  var R_INNER = 0.4;
  var R_OUTER = 0.85;
  var R_UNKNOWN = 0.94;
  var ANGLE_OFFSET = 0.62;
  var SVG_NS = "http://www.w3.org/2000/svg";
  var LABEL_COUNT = 6;
  var LABEL_COUNT_NARROW = 1;
  var NARROW_QUERY = "(max-width: 720px)";

  var LABEL_NAMES = {
    method_adoption: "方法采用",
    resource_reuse: "资源复用",
    extension: "基于原作扩展",
    positive_evaluation: "正面评价",
    background_mention: "背景提及",
    limitation_criticism: "局限讨论"
  };
  var TIMING_NAMES = {
    before_publication: "获奖早于论文发表",
    same_year: "获奖与论文同年",
    after_publication: "获奖晚于论文发表",
    unknown: "获奖时点未知"
  };
  var CONTEXT_NAMES = {
    not_checked: "未核查",
    reference_not_matched: "参考文献未匹配",
    citation_not_located: "正文引用未定位",
    grouped_attribution_ambiguous: "成组归因歧义",
    grouped_citation_attribution_ambiguous: "成组引用归因歧义",
    ambiguous: "归因歧义",
    reviewed: "已复核"
  };
  var FULLTEXT_NAMES = {
    not_attempted: "未尝试获取全文",
    unavailable: "全文不可得",
    unreadable: "全文无法解析",
    parsed: "全文已解析"
  };
  var FULLTEXT_READ_TEXT = {
    parsed: "已读取全文",
    unavailable: "未读取正文：全文不可得",
    unreadable: "未读取正文：全文无法解析",
    not_attempted: "未读取正文：未尝试获取全文"
  };
  var REFERENCE_NAMES = {
    not_checked: "参考文献未核查",
    matched: "参考文献已匹配",
    found: "参考文献已找到",
    unmatched: "参考文献未匹配",
    unavailable: "参考文献不可用"
  };
  var ATTRIBUTION_NAMES = {
    supported: "已归因到目标代表作",
    pending_review: "待核查",
    reviewed: "已归因到目标代表作",
    attributed: "已归因到目标代表作",
    ambiguous: "归因歧义",
    grouped_attribution_ambiguous: "成组归因歧义",
    grouped_citation_attribution_ambiguous: "成组引用归因歧义",
    not_attributable: "无法单独归因"
  };
  var AMBIGUOUS_STATUSES = {
    ambiguous: true,
    grouped_attribution_ambiguous: true,
    grouped_citation_attribution_ambiguous: true
  };
  var STATUS_MAPS = {
    context: CONTEXT_NAMES,
    fulltext: FULLTEXT_NAMES,
    reference: REFERENCE_NAMES,
    attribution: ATTRIBUTION_NAMES,
    label: LABEL_NAMES
  };
  var TONE_BY_STATUS = {
    reviewed: "ok",
    matched: "ok",
    found: "ok",
    parsed: "ok",
    attributed: "ok",
    supported: "ok",
    pending_review: "warn",
    ambiguous: "warn",
    grouped_attribution_ambiguous: "warn",
    grouped_citation_attribution_ambiguous: "warn",
    not_attempted: "muted",
    not_checked: "muted",
    unavailable: "miss",
    unreadable: "miss",
    unmatched: "miss",
    reference_not_matched: "miss",
    citation_not_located: "miss",
    not_attributable: "warn"
  };

  var STAR_STATUS_NAMES = {
    positive: "正向影响",
    context: "背景或局限",
    partial: "部分核实",
    collective: "仅有合引",
    insufficient: "证据不足",
    unreviewed: "尚未核查"
  };
  var GAP_NAMES = {
    gap_fulltext: "缺少全文",
    gap_group: "仅合引",
    gap_reference: "文末未匹配",
    gap_body: "正文未定位",
    gap_other: "其他待核实"
  };
  var OVERVIEW_NAMES = {
    positive: "正向影响", context: "背景或局限", partial: "部分核实",
    gaps: "待核实", unreviewed: "尚未核查"
  };
  var SCORE_CONTRIBUTION_NAMES = {
    relevance: "相关性",
    fulltext: "全文线索",
    prestige: "作者声望"
  };
  var PROGRESS_DEFS = [
    { value: "no_ledger", name: "尚无正文核查记录" },
    { value: "fulltext_missing", name: "全文状态未记录" },
    { value: "fulltext_unavailable", name: "全文不可得" },
    { value: "fulltext_unreadable", name: "全文无法解析" },
    { value: "fulltext_not_attempted", name: "未尝试获取全文" },
    { value: "reference_missing", name: "参考文献状态未记录" },
    { value: "reference_unmatched", name: "参考文献未匹配" },
    { value: "reference_unavailable", name: "参考文献不可用" },
    { value: "body_not_located", name: "正文引用未定位" },
    { value: "context_missing", name: "核查状态未记录" },
    { value: "not_checked", name: "未核查" },
    { value: "located_pending_review", name: "已定位 · 待核查" },
    { value: "grouped_ambiguous", name: "合引语境待核查" },
    { value: "partial", name: "部分已核查" },
    { value: "reviewed", name: "已核查" }
  ];
  var PROGRESS_NAMES = {};
  PROGRESS_DEFS.forEach(function (def) { PROGRESS_NAMES[def.value] = def.name; });
  var POSITIVE_LABELS = ["method_adoption", "extension", "resource_reuse", "positive_evaluation"];
  var OUTCOMES = [
    { key: "supported", name: "至少一处原文已核实且可单独归因到代表作", short: "有单篇证据", matches: s => s.confirmedLabels.length > 0 },
    { key: "gaps", name: "已有核查记录，暂缺单篇归因证据", short: "待核实", matches: s => !!s.gap },
    ...Object.entries(GAP_NAMES).map(([key, name]) => ({
      key, name, short: name, matches: star => star.gap === key
    })),
    { key: "reviewed", name: "有正文核查记录", short: "有记录", matches: star => !!star.ledgerRow },
    ...Object.entries(STAR_STATUS_NAMES).map(([key, name]) => ({
      key, name, short: name, matches: star => star.status === key
    })),
    { key: "filtered", name: "报告中已排除正向影响的背景提及或局限讨论", short: "报告已过滤", matches: s => s.outcome === "filtered" },
    { key: "unknown", name: "报告中单篇用途未完全确认", short: "单篇归因未定", matches: s => s.outcome === "unknown" },
    { key: "honor_positive", name: "有已核验头衔的作者参与，正文有正向影响证据", short: "知名学者参与 · 正向引用", matches: s =>
      s.verifiedHonors.length > 0 && s.outcome === "positive" },
    { key: "honor_method_praise", name: "有核验头衔作者参与 · 方法采用且获明确肯定", short: "已核验头衔 · 采用且肯定", matches: s =>
      s.verifiedHonors.length > 0 && s.confirmedLabels.includes("method_adoption") && s.confirmedLabels.includes("positive_evaluation") },
    { key: "method", name: "直接采用方法", short: "单篇方法采用", matches: s => s.confirmedLabels.includes("method_adoption") },
    { key: "praise", name: "明确正面评价", short: "单篇正面评价", matches: s => s.confirmedLabels.includes("positive_evaluation") },
    { key: "extension", name: "基于原作扩展", short: "单篇扩展", matches: s => s.confirmedLabels.includes("extension") },
    { key: "resource_only", name: "数据或资源复用（未确认方法采用或扩展）", short: "仅资源复用", matches: s =>
      s.progress === "reviewed" && !s.hasGroup && s.confirmedLabels.includes("resource_reuse") &&
      !s.confirmedLabels.includes("method_adoption") && !s.confirmedLabels.includes("extension") },
    { key: "limitation", name: "负向评价或局限讨论", short: "单篇局限讨论", matches: s => s.confirmedLabels.includes("limitation_criticism") },
    { key: "background_only", name: "仅背景提及", short: "仅背景提及", matches: s =>
      s.outcome === "filtered" && s.confirmedLabels.length === 1 && s.confirmedLabels[0] === "background_mention" },
    { key: "no_fulltext", name: "缺少全文 · 用途未知", short: "缺全文 · 用途未知", matches: s => s.progress === "fulltext_unavailable" },
    { key: "ambiguous", name: "包含无法单独归因的合引", short: "含合引", matches: s => s.hasGroup },
    { key: "pdf_review", name: "PDF 版本、短引或位置需要复核", short: "PDF 待复核", matches: s => s.ledgerRow?.pdf_audit?.needs_review },
    { key: "pending", name: "尚无正文核查记录", short: "尚无核查记录", matches: s => !s.ledgerRow }
  ];
  var FACET_CONTAINERS = {
    nature: "facet-nature-chips",
    attribution: "facet-attribution-chips",
    progress: "facet-progress-chips",
    honor: "facet-honor-chips",
    screen: "facet-screen-chips",
    scholar: "facet-scholar-chips",
    handoff: "facet-handoff-chips"
  };

  var COVERAGE_STAGES = [
    { key: "retrieval_candidates", name: "已返回的去重候选", denominator: "成功检索的候选论文对总数" },
    { key: "entered_review_queue", name: "交接队列已回传记录", denominator: "全文交接队列中的论文对" },
    { key: "preflight_deferred", name: "预检暂缓", denominator: "主队列与暂缓合计" },
    { key: "fulltext_attempted", name: "尝试获取全文", denominator: "有核查记录的论文对" },
    { key: "fulltext_readable", name: "全文可读", denominator: "尝试获取全文的论文对" },
    { key: "reference_matched", name: "参考文献匹配", denominator: "全文可读的论文对" },
    { key: "body_context_located", name: "已登记正文位置", denominator: "参考文献匹配的论文对" },
    { key: "supported_pairs", name: "有单篇证据", denominator: "有核查记录的论文对" },
    { key: "grouped_attribution_ambiguous", name: "成组归因歧义", denominator: "正文已定位的论文对" },
    { key: "usage_unknown", name: "用途未知", denominator: "有核查记录的论文对" }
  ];

  var ECOSYSTEM_KNOWN_FIELDS = {
    exclusion_reason: true,
    pilot_preview: true,
    source_kind: true,
    is_pilot: true,
    run_id: true,
    target_work_id: true,
    target_title: true,
    target_url: true,
    resource_type: true,
    resource_url: true,
    external_user_or_project: true,
    connection_basis: true,
    evidence_excerpt: true,
    checked_at: true,
    allowed_conclusion: true,
    source_url: true,
    evidence_url: true,
    author_url: true,
    implementation_url: true,
    configuration_url: true,
    ecosystem_evidence_id: true,
    related_evidence_id: true,
    stars: true,
    forks: true,
    downloads: true
  };

  var state = {
    data: null,
    stars: [],
    targets: [],
    filters: {
      target: null,
      outcome: "all",
      nature: "all",
      attribution: "all",
      progress: "all",
      honor: "all",
      screen: "all",
      scholar: "all",
      handoff: "all",
      source: "all",
      query: ""
    },
    plotPage: 0,
    selectedKey: null,
    lastTrigger: null,
    hoverKey: null,
    hoverScope: null,
    pane: "graph"
  };

  var drawer = document.getElementById("paper-drawer");

  function h(tag, options, children) {
    var node = document.createElement(tag);
    options = options || {};
    if (options.className) node.className = options.className;
    if (options.text !== undefined && options.text !== null) node.textContent = String(options.text);
    if (options.title) node.title = options.title;
    if (options.attrs) {
      Object.keys(options.attrs).forEach(function (name) {
        node.setAttribute(name, options.attrs[name]);
      });
    }
    (children || []).forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    });
    return node;
  }

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function overlaps(ax, ay, aw, ah, bx, by, bw, bh) {
    return ax < bx + bw && ax + aw > bx && ay < by + bh && ay + ah > by;
  }

  function isSafeUrl(url) {
    if (typeof url !== "string" || !url) return false;
    try {
      var parsed = new URL(url);
      return parsed.protocol === "http:" || parsed.protocol === "https:";
    } catch (error) {
      return false;
    }
  }

  function linkNode(url, text) {
    if (!isSafeUrl(url)) {
      return h("span", { className: "raw-url", text: text || describe(url) });
    }
    return h("a", {
      className: "source-link",
      text: text || url,
      attrs: { href: url, target: "_blank", rel: "noreferrer" }
    });
  }

  function exactMarkers(values) {
    var seen = Object.create(null);
    var out = [];
    (values || []).forEach(function (value) {
      if (typeof value !== "string") return;
      var marker = value.trim();
      if (!marker || seen[marker]) return;
      seen[marker] = true;
      out.push(marker);
    });
    return out;
  }

  function markedNodes(text, markers) {
    var value = typeof text === "string" ? text : "";
    if (!value) return [];
    var list = exactMarkers(markers);
    if (!list.length) return [document.createTextNode(value)];

    var ranges = [];
    list.forEach(function (marker) {
      var at = value.indexOf(marker);
      while (at !== -1) {
        ranges.push({ start: at, end: at + marker.length });
        at = value.indexOf(marker, at + marker.length);
      }
    });
    if (!ranges.length) return [document.createTextNode(value)];

    ranges.sort(function (a, b) {
      return a.start !== b.start ? a.start - b.start : b.end - a.end;
    });

    var nodes = [];
    var cursor = 0;
    ranges.forEach(function (range) {
      if (range.start < cursor) return;
      if (range.start > cursor) nodes.push(document.createTextNode(value.slice(cursor, range.start)));
      nodes.push(h("mark", { className: "cite-mark", text: value.slice(range.start, range.end) }));
      cursor = range.end;
    });
    if (cursor < value.length) nodes.push(document.createTextNode(value.slice(cursor)));
    return nodes;
  }

  function rowMarkers(row) {
    if (!row || !Array.isArray(row.occurrences)) return [];
    return row.occurrences.map(function (occurrence) {
      return occurrence && occurrence.marker;
    });
  }

  function overlapLabels(row) {
    return row?.overlap_labels ?? row?.author_overlap;
  }

  function describe(value) {
    if (value === null || value === undefined || value === "") return "未知";
    if (typeof value === "string") return value;
    if (typeof value === "number" || typeof value === "boolean") return String(value);
    if (Array.isArray(value)) {
      if (!value.length) return "未记录";
      return value.map(describe).join("、");
    }
    var parts = Object.keys(value)
      .filter(function (key) {
        return value[key] !== null && value[key] !== undefined && value[key] !== "";
      })
      .map(function (key) {
        return key + "：" + describe(value[key]);
      });
    return parts.length ? parts.join("；") : "未记录";
  }

  function describeOr(value, fallback) {
    if (value === null || value === undefined || value === "") return fallback;
    return describe(value);
  }

  function statusBadge(kind, value) {
    var names = STATUS_MAPS[kind] || {};
    var hasValue = value !== null && value !== undefined && value !== "";
    var known = hasValue && Object.prototype.hasOwnProperty.call(names, value);
    var text = !hasValue ? "未知" : known ? names[value] : value + "（未登记取值）";
    var tone = !hasValue ? "muted" : TONE_BY_STATUS[value] || "neutral";
    return h("span", {
      className: "badge badge-" + tone,
      text: text,
      title: hasValue ? "原始取值：" + value : "记录中缺失该字段"
    });
  }

  function labelChip(label) {
    var known = Object.prototype.hasOwnProperty.call(LABEL_NAMES, label);
    return h("span", {
      className: "chip chip-label",
      text: known ? LABEL_NAMES[label] : label + "（未登记标签）",
      title: "原始取值：" + label
    });
  }

  function numberOrNull(value) {
    if (typeof value === "number" && isFinite(value)) return value;
    if (typeof value === "string" && value.trim() !== "") {
      var parsed = Number(value);
      if (isFinite(parsed)) return parsed;
    }
    return null;
  }

  function formatScore(value) {
    if (typeof value !== "number" || !isFinite(value)) return "未知";
    return value.toFixed(6).replace(/0+$/, "").replace(/\.$/, "");
  }

  function slug(value) {
    var text = String(value === null || value === undefined ? "" : value)
      .replace(/[^A-Za-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "");
    return text || "x";
  }

  function normalizeWorkId(value) {
    if (value === null || value === undefined) return "";
    var text = String(value).trim();
    if (!text) return "";
    var url = text.match(/^(?:https?:\/\/)?(?:(?:www\.)?openalex\.org|api\.openalex\.org\/works)\/(W\d+)\/?$/i);
    if (url) return url[1].toUpperCase();
    var bare = text.match(/^(W\d+)$/i);
    if (bare) return bare[1].toUpperCase();
    return text;
  }

  function mergeKeyOf(row) {
    return [isPilot(row) ? "pilot" : "formal", normalizeWorkId(row.target_work_id),
      normalizeWorkId(row.citing_work_id)].join("\u0000");
  }

  function isPilot(row) {
    return row.source_kind === "pilot" || row.is_pilot === true;
  }

  function contextStatus(row) {
    return (row.citation_context && row.citation_context.status) || null;
  }

  function isAmbiguousRow(row) {
    return AMBIGUOUS_STATUSES[contextStatus(row)] === true;
  }

  function isRegisteredLabel(label) {
    return Object.prototype.hasOwnProperty.call(LABEL_NAMES, label);
  }

  function rowReviewed(row) {
    return contextStatus(row) === "reviewed";
  }

  function fulltextParsed(row) {
    return ((row.fulltext || {}).status) === "parsed";
  }

  function referenceLocated(row) {
    var status = (row.reference_match || {}).status;
    return status === "matched" || status === "found";
  }

  function isAmbiguousOccurrence(row, occurrence) {
    return AMBIGUOUS_STATUSES[occurrence.attribution_status || contextStatus(row)] === true;
  }

  function occurrenceConfirmedLabels(row, occurrence) {
    if (Array.isArray(occurrence.confirmed_labels)) return occurrence.confirmed_labels;
    // Earlier dashboards contain only the raw occurrence labels.
    var attribution = occurrence.attribution_status || contextStatus(row);
    if (!rowReviewed(row) || !fulltextParsed(row) || !referenceLocated(row) ||
        (attribution !== "attributed" && attribution !== "reviewed") ||
        !occurrence.excerpt || !occurrence.excerpt.trim() || !occurrence.locator) return [];
    return (occurrence.labels || []).filter(isRegisteredLabel);
  }

  function confirmedLabels(row) {
    var labels = [];
    (row.occurrences || []).forEach(function (occurrence) {
      occurrenceConfirmedLabels(row, occurrence).forEach(function (label) {
        if (labels.indexOf(label) === -1) labels.push(label);
      });
    });
    return labels;
  }

  function progressKey(row) {
    if (!row) return "no_ledger";
    var fulltext = (row.fulltext || {}).status;
    if (fulltext !== "parsed") return "fulltext_" + (fulltext || "missing");
    var context = contextStatus(row);
    var reference = (row.reference_match || {}).status;
    if (context === "reference_not_matched") return "reference_unmatched";
    if (!referenceLocated(row)) return "reference_" + (reference || "missing");
    if (context === "citation_not_located") return "body_not_located";
    if (context === "not_checked" && row.body_context_located) return "located_pending_review";
    if (isAmbiguousRow(row)) return "grouped_ambiguous";
    return context || "context_missing";
  }

  function progressName(flag) {
    if (PROGRESS_NAMES[flag]) return PROGRESS_NAMES[flag];
    var raw = flag.indexOf("context:") === 0 ? flag.slice(8) : flag;
    return raw + "（未登记取值）";
  }

  function locatorText(value) {
    if (value === null || value === undefined || value === "") return "未知";
    if (typeof value === "string") return value;
    return describe(value);
  }

  function briefTitle(title) {
    var text = String(title === null || title === undefined ? "" : title).trim();
    if (!text) return "";
    var colon = text.indexOf(":");
    if (colon > 0 && colon <= 26) return text.slice(0, colon).trim();
    var words = text.split(/\s+/).slice(0, 3).join(" ");
    return words.length > 26 ? words.slice(0, 25).trim() + "…" : words;
  }

  function yearText(star) {
    if (star.publicationYear === null || star.publicationYear === undefined || star.publicationYear === "") return "";
    return String(star.publicationYear);
  }

  function fieldRow(term, valueNode) {
    return h("div", { className: "field-row" }, [
      h("dt", { text: term }),
      h("dd", {}, [valueNode])
    ]);
  }

  function railItem(className, key, value) {
    return h("span", { className: "rail-item " + className }, [
      h("span", { className: "rail-key", text: key }),
      h("span", { className: "rail-value", text: value })
    ]);
  }

  function stripRail(row, occurrence) {
    var raw = occurrence.attribution_status;
    var hasRaw = raw !== null && raw !== undefined && raw !== "";
    var effective = rowReviewed(row) ? "reviewed" : null;
    var badge = occurrence.group_labels?.length ? null : statusBadge("attribution", hasRaw ? raw : effective);
    if (badge && !hasRaw && effective) {
      badge.title = "此片段沿用论文对的归因记录";
    }

    var id = occurrence.evidence_id;
    var linked = id && document.getElementById("report-link");
    return h("div", { className: "occurrence-head strip-rail" }, [
      linked ? h("a", {
        className: "evidence-id",
        text: id + " ↗",
        title: "定位到调研报告中的这条证据",
        attrs: { href: "../report.html#" + encodeURIComponent(id) }
      }) : h("code", { className: "evidence-id", text: id || "无编号" }),
      occurrence.marker ? railItem("occurrence-marker", "标记", describe(occurrence.marker)) : null,
      railItem("occurrence-locator", "位置", locatorText(occurrence.locator)),
      badge
    ]);
  }

  function pdfCheckNode(audit, check) {
    if (!check) return null;
    var bundled = audit.bundled && document.getElementById("report-link");
    function pageLink(page, text) {
      return h("a", {
        className: "source-link",
        text: text + " ↗",
        attrs: { href: "../sources/" + audit.sha256 + ".pdf#page=" + page, target: "_blank", rel: "noreferrer" }
      });
    }
    if (check.status === "matched" && bundled) return pageLink(check.page, check.message);
    var note = h("span", { className: check.status === "matched" ? "" : "note note-ambiguous", text: check.message });
    if (check.matching_pages?.length) {
      note.append(" · 相同文字见");
      check.matching_pages.forEach((page, index) => {
        var label = "第 " + page + " 页";
        note.append(index ? "、" : "", bundled ? pageLink(page, label) : label);
      });
    }
    return note;
  }

  function citationStrip(row, occurrence, compact = false) {
    var ambiguous = isAmbiguousOccurrence(row, occurrence);
    var confirmed = occurrenceConfirmedLabels(row, occurrence);
    var group = occurrence.group_labels || [];
    var rawLabels = occurrence.labels || [];
    var unconfirmed = rawLabels.filter(function (label) {
      return confirmed.indexOf(label) === -1;
    });

    var excerpt = hasText(occurrence.excerpt) ? occurrence.excerpt : "";
    var quote = excerpt;
    // 评价依据可能在引文标记的下一句。
    if (compact && !group.length && occurrence.marker && excerpt.length > 240 && !confirmed.includes("positive_evaluation")) {
      var sentences = new Intl.Segmenter("zh-CN", { granularity: "sentence" }).segment(excerpt);
      var matches = Array.from(sentences).filter(item => item.segment.includes(occurrence.marker));
      if (matches.length === 1) quote = matches[0].segment.trim();
    }
    var body = [
      pdfCheckNode(row.pdf_audit, occurrence.pdf_check),
      h("blockquote", { className: "excerpt" }, markedNodes(quote || "尚无可引用原文", [occurrence.marker]))
    ];
    if (quote !== excerpt) {
      body.push(h("details", { className: "quote-context" }, [
        h("summary", { text: "查看完整上下文" }),
        h("blockquote", { className: "excerpt" }, markedNodes(excerpt, [occurrence.marker]))
      ]));
    }

    if (group.length) {
      body.push(h("p", { className: "occurrence-labels group-role" }, [
        h("span", { className: "row-label", text: "共同归因" }), ...group.map(labelChip)
      ]));
    } else if (confirmed.length && (!compact || row.occurrences.length > 1)) {
      body.push(h("p", { className: "occurrence-labels" }, [h("span", { className: "row-label", text: "单独归因" })].concat(
        confirmed.map(labelChip)
      )));
    } else if (!confirmed.length && !ambiguous) {
      body.push(h("p", { className: "occurrence-labels occurrence-labels-none", text: "引用性质尚未确认" }));
    }

    if (unconfirmed.length) {
      body.push(h("p", { className: "occurrence-labels occurrence-labels-none" }, [
        h("span", { className: "row-label", text: "登记但未计入的标签：" })
      ].concat(unconfirmed.map(labelChip))));
    }

    if (ambiguous && !group.length) {
      body.push(h("p", {
        className: "occurrence-ambiguous",
        text: "这处引用同时指向多篇论文，无法单独确认目标代表作的贡献。"
      }));
    }

    var reason = group.length ? occurrence.classification.model_reason : occurrence.reason;
    if (hasText(reason)) {
      body.push(h("p", { className: "reason" }, [h("span", { className: "row-label", text: "判断理由：" })].concat(
        markedNodes(reason, [occurrence.marker])
      )));
    }
    if (occurrence.without_passage) {
      body.push(h("details", { className: "passage-impact" }, [
        h("summary", { text: "缺少这段原文，结论会怎样？" }),
        h("p", { text: occurrence.without_passage })
      ]));
    }
    if (occurrence.source_url) {
      body.push(h("p", { className: "occurrence-source" }, [
        h("span", { className: "row-label", text: "原文来源：" }),
        linkNode(occurrence.source_url, occurrence.source_url)
      ]));
    }

    return h("li", {
      className: "occurrence strip" + (group.length ? " occurrence-group" : ambiguous ? " occurrence-ambiguous" : "")
    }, [stripRail(row, occurrence), h("div", { className: "strip-body" }, body)]);
  }

  function pairWorks(row) {
    return h("div", { className: "pair-works" }, [
      h("div", { className: "work work-target" }, [
        h("p", { className: "pair-role", text: "目标代表作" }),
        h("h3", { className: "pair-title", text: row.target_title || row.target_work_id || "未命名代表作" })
      ]),
      h("div", { className: "work-link", attrs: { "aria-hidden": "true" } }, [
        h("span", { className: "work-link-label", text: "引用" })
      ]),
      h("div", { className: "work work-citing" }, [
        h("p", { className: "pair-role", text: "引用论文" }),
        h("h4", { className: "pair-citing", text: row.citing_title || row.citing_work_id || "未命名引用论文" })
      ])
    ]);
  }

  function pairHead(row) {
    var fulltext = row.fulltext || {};
    var reference = row.reference_match || {};
    var pilot = isPilot(row);

    var badges = [
      h("span", {
        className: "badge " + (pilot ? "badge-pilot" : "badge-formal"),
        text: pilot ? "练习样例" : "正式检索"
      }),
      statusBadge("context", contextStatus(row)),
      statusBadge("fulltext", fulltext.status || null),
      reference.status === "not_checked" ? null : statusBadge("reference", reference.status || null)
    ];

    return h("header", { className: "pair-head" }, [
      pairWorks(row),
      h("div", { className: "badge-row" }, badges)
    ]);
  }

  function workLink(value) {
    var id = normalizeWorkId(value);
    if (!/^W\d+$/.test(id)) return h("code", { text: describe(value) });
    return linkNode("https://openalex.org/" + id, id + " ↗");
  }

  function authorNames(authors) {
    return (authors || []).map(author => typeof author === "string" ? author : author.name).filter(Boolean);
  }

  function byline(names) {
    if (names.length < 2) return h("span", { text: names[0] || "未记录" });
    return h("details", { className: "byline" }, [
      h("summary", { text: names[0] + " 等 " + names.length + " 人" }),
      h("p", { text: names.join("、") })
    ]);
  }

  function pairFieldRows(row) {
    var fulltext = row.fulltext || {};
    var reference = row.reference_match || {};
    var doi = row.citing_doi;
    var doiUrl = doi?.startsWith("10.") ? "https://doi.org/" + doi : doi;

    return [
      fieldRow("目标作品 ID", workLink(row.target_work_id)),
      fieldRow("引用作品 ID", workLink(row.citing_work_id)),
      fieldRow("引用论文 DOI", doi ? linkNode(doiUrl, "出版页面 ↗") : h("span", { text: "未知" })),
      fieldRow(row.retrieval_authors ? "引用作者（检索）" : "引用作者",
        byline(authorNames(row.retrieval_authors || row.citing_authors))),
      fieldRow("原作作者参与", h("span", {
        className: (overlapLabels(row) || []).length ? "overlap overlap-yes" : "overlap",
        text: describe(overlapLabels(row))
      })),
      fieldRow("全文状态", statusBadge("fulltext", fulltext.status || null)),
      fieldRow("全文版本", h("span", { text: describe(fulltext.version) })),
      fieldRow("解析工具", h("span", { text: describe(fulltext.parser) })),
      fieldRow("核查日期", h("span", { text: describe(fulltext.checked_at) })),
      fieldRow("全文地址", (fulltext.final_url || fulltext.url)
        ? linkNode(fulltext.final_url || fulltext.url, "查看全文 ↗")
        : h("span", { text: "未知" })),
      fieldRow("参考文献标记", h("span", { text: describe(reference.marker || reference.citation_marker) })),
      fieldRow("参考文献位置", h("span", { text: locatorText(reference.locator || reference.page) }))
    ];
  }

  function pairFields(row) {
    return h("dl", { className: "field-list" }, pairFieldRows(row));
  }

  function pairNotes(row) {
    var notes = [];
    if (row.pdf_audit?.message) {
      notes.push(h("p", { className: "note note-ambiguous", text: row.pdf_audit.message }));
    }
    if (row.pdf_audit?.reference) {
      notes.push(h("p", { className: "occurrence-source" }, [
        "参考文献 · ", pdfCheckNode(row.pdf_audit, row.pdf_audit.reference)
      ]));
    }
    if (isPilot(row)) {
      notes.push(h("p", { className: "note note-pilot", text: "试跑练习记录，不计入正式覆盖统计，也不作为课程结论。" }));
    }
    if (isAmbiguousRow(row)) {
      notes.push(h("p", { className: "note note-ambiguous", text: "成组引文无法将贡献单独归到目标代表作，不据此确认正面评价或方法采用。" }));
    }
    if ((overlapLabels(row) || []).length) {
      notes.push(h("p", { className: "note note-overlap", text: "这篇引用论文的作者中有原作作者。" }));
    }
    return notes;
  }

  function pairClassName(row) {
    return "pair" + (isPilot(row) ? " pair-pilot" : "") + (isAmbiguousRow(row) ? " pair-ambiguous" : "");
  }

  function pairNode(row, anchorId) {
    var occurrences = row.occurrences || [];
    var children = [pairHead(row)].concat(pairNotes(row));

    if (!occurrences.length) {
      children.push(h("p", { className: "note note-empty", text: "本条核查记录尚无可定位的正文片段。" }));
    } else {
      children.push(h("ol", { className: "occurrence-list" }, occurrences.map(function (occurrence) {
        return citationStrip(row, occurrence);
      })));
    }

    children.push(pairFields(row));
    children.push(h("details", { className: "raw-record" }, [
      h("summary", { text: "查看原始账本记录" }),
      h("pre", { text: JSON.stringify(row, null, 2) })
    ]));

    return h("article", {
      className: pairClassName(row),
      attrs: { id: anchorId, tabindex: "-1" }
    }, children);
  }

  /* 节点构建：账本与 graph_candidates 按规范化论文对合并 */

  function normalizeHonors(raw) {
    if (!Array.isArray(raw)) return [];
    return raw.filter(function (item) {
      return item && typeof item === "object";
    }).map(function (item) {
      var sourceUrl = item.source_url || "";
      var status = item.status === undefined || item.status === null || item.status === ""
        ? "source_verified"
        : item.status;
      var title = typeof item.honor === "string" ? item.honor.trim() : "";
      return {
        name: item.name || "",
        honor: item.honor || "",
        award_year: item.award_year === undefined ? null : item.award_year,
        timing: item.timing === undefined ? null : item.timing,
        status: status,
        source_url: sourceUrl,
        verified: isSafeUrl(sourceUrl) && status === "source_verified" && title !== "",
        raw: item
      };
    });
  }

  function normalizeCandidate(raw) {
    if (!raw || typeof raw !== "object" || !raw.citing_work_id) return null;
    return {
      target_work_id: raw.target_work_id || "",
      target_title: raw.target_title || "",
      citing_work_id: raw.citing_work_id,
      citing_title: raw.citing_title || "",
      citing_authors: raw.citing_authors || [],
      citing_doi: raw.citing_doi || "",
      merged_work_ids: raw.merged_work_ids || [],
      publication_year: raw.publication_year === undefined ? null : raw.publication_year,
      priority_score: numberOrNull(raw.priority_score),
      score_contributions: raw.score_contributions || null,
      honors: normalizeHonors(raw.honors),
      source_kind: raw.source_kind || null,
      screening: raw.screening_status ?? null,
      scholar: raw.important_scholar_citation ?? null,
      handoff: raw.in_fulltext_handoff ?? null
    };
  }

  function mergeCandidate(star, candidate) {
    if (!star.targetTitle && candidate.target_title) star.targetTitle = candidate.target_title;
    if (!star.citingTitle && candidate.citing_title) star.citingTitle = candidate.citing_title;
    star.authors = candidate.citing_authors;
    if (!star.citingDoi && candidate.citing_doi) star.citingDoi = candidate.citing_doi;
    if (star.publicationYear === null && candidate.publication_year !== null && candidate.publication_year !== undefined) {
      star.publicationYear = candidate.publication_year;
    }
    if (star.priorityScore === null && candidate.priority_score !== null) star.priorityScore = candidate.priority_score;
    if (!star.scoreContributions && candidate.score_contributions) star.scoreContributions = candidate.score_contributions;
    if (!star.ledgerRow?.verified_honors) star.honors = candidate.honors;
    star.mergedIds = [...new Set([...star.mergedIds, ...candidate.merged_work_ids])];
    star.screening = candidate.screening;
    star.scholar = candidate.scholar;
    star.handoff = candidate.handoff;
    if (candidate.source_kind === "pilot") star.sourceKind = "pilot";
    else if (!star.sourceKind && candidate.source_kind) star.sourceKind = candidate.source_kind;
  }

  function decorateStar(star) {
    var row = star.ledgerRow;
    star.confirmedLabels = row ? confirmedLabels(row) : [];
    star.progress = progressKey(row);
    star.occurrences = row?.occurrences || [];
    star.hasGroup = star.occurrences.some(hit => isAmbiguousOccurrence(row, hit));
    star.groupLabels = [...new Set(star.occurrences.flatMap(hit => hit.group_labels || []))];
    var reviewed = star.occurrences.filter(hit =>
      occurrenceConfirmedLabels(row, hit).length || hit.group_labels?.length).length;
    if (reviewed) star.progress = reviewed === star.occurrences.length ? "reviewed" : "partial";
    star.verifiedHonors = star.honors.filter(function (honor) { return honor.verified; });
    star.outcome = row?.outcome;
    if (row && !star.outcome) {
      // Older offline exports only carry labels.
      star.outcome = star.confirmedLabels.length ? "filtered" : "unknown";
      if (star.confirmedLabels.some(label => POSITIVE_LABELS.includes(label))) star.outcome = "positive";
    }
    // 同一论文对只占一个星点，优先展示可单独归因的证据。
    if (!row) star.status = "unreviewed";
    else if (star.outcome === "positive") star.status = "positive";
    else if (star.outcome === "unknown" && star.confirmedLabels.length) star.status = "partial";
    else if (star.confirmedLabels.length) star.status = "context";
    else if (star.groupLabels.length) star.status = "collective";
    else star.status = "insufficient";
    if (row && !star.confirmedLabels.length) {
      if (star.progress === "fulltext_unavailable") star.gap = "gap_fulltext";
      else if (star.progress === "reference_unmatched") star.gap = "gap_reference";
      else if (star.progress === "body_not_located") star.gap = "gap_body";
      else if (star.hasGroup && star.occurrences.every(hit => isAmbiguousOccurrence(row, hit))) star.gap = "gap_group";
      else star.gap = "gap_other";
    }
    star.outcomes = OUTCOMES.filter(outcome => outcome.matches(star)).map(outcome => outcome.key);
    star.scoreKnown = typeof star.priorityScore === "number" && isFinite(star.priorityScore);
    star.pilot = star.sourceKind !== "formal";
    star.sourceLabel = star.sourceKind === "formal"
      ? "正式检索"
      : star.sourceKind === "pilot" ? "练习样例" : "来源未标注 · 按练习样例处理";
    var reviewedAuthors = authorNames(row?.citing_authors);
    if (!star.authors?.length) star.authors = row?.retrieval_authors || reviewedAuthors;
    star.searchText = [
      star.citingTitle, star.citingId, star.citingDoi, ...star.mergedIds, ...star.authors,
      ...reviewedAuthors, ...(overlapLabels(row) || []), ...star.verifiedHonors.flatMap(item => [item.name, item.honor]),
      ...star.occurrences.flatMap(item => [item.evidence_id, item.evidence_key])
    ].join(" ").toLowerCase();
  }

  function buildStars(data) {
    var ledger = Array.isArray(data.ledger) ? data.ledger : [];
    var byMergeKey = {};
    var stars = [];

    ledger.forEach(function (row) {
      var mergeKey = mergeKeyOf(row);
      if (byMergeKey[mergeKey]) return;
      var star = {
        mergeKey: mergeKey,
        targetId: normalizeWorkId(row.target_work_id),
        targetTitle: row.target_title || "",
        citingId: normalizeWorkId(row.citing_work_id),
        mergedIds: row.merged_work_ids || [],
        citingTitle: row.citing_title || "",
        citingDoi: row.citing_doi || "",
        publicationYear: null,
        priorityScore: null,
        scoreContributions: null,
        honors: normalizeHonors(row.verified_honors),
        sourceKind: isPilot(row) ? "pilot" : "formal",
        screening: null,
        scholar: null,
        handoff: null,
        ledgerRow: row
      };
      byMergeKey[mergeKey] = star;
      stars.push(star);
    });

    (Array.isArray(data.graph_candidates) ? data.graph_candidates : []).forEach(function (raw) {
      var candidate = normalizeCandidate(raw);
      if (!candidate) return;
      var mergeKey = mergeKeyOf(candidate);
      var star = byMergeKey[mergeKey];
      if (!star) {
        star = {
          mergeKey: mergeKey,
          targetId: normalizeWorkId(candidate.target_work_id),
          targetTitle: "",
          citingId: normalizeWorkId(candidate.citing_work_id),
          mergedIds: [],
          citingTitle: "",
          citingDoi: "",
          publicationYear: null,
          priorityScore: null,
          scoreContributions: null,
          honors: [],
          sourceKind: null,
          screening: null,
          scholar: null,
          handoff: null,
          ledgerRow: null
        };
        byMergeKey[mergeKey] = star;
        stars.push(star);
      }
      mergeCandidate(star, candidate);
    });

    var usedKeys = {};
    stars.forEach(function (star) {
      var queue = data.coverage?.handoff_by_work?.[star.targetId];
      star.deferredReason = queue?.deferred?.[star.citingId];
      if (queue && star.ledgerRow && star.sourceKind === "formal") {
        star.handoff = !queue.outside.includes(star.citingId);
      }
      var base = slug(star.targetId) + "-" + slug(star.citingId);
      var key = base;
      var counter = 2;
      while (usedKeys[key]) {
        key = base + "-" + counter;
        counter += 1;
      }
      usedKeys[key] = true;
      star.key = key;
      star.anchorId = "ledger-" + key;
      decorateStar(star);
    });

    return stars;
  }

  function buildTargets(stars, run) {
    var map = {};
    var list = [];

    Object.entries(run?.works || {}).forEach(function ([id, work]) {
      var target = { id: id, title: work.title, stars: [], retrieval: work };
      map[id] = target;
      list.push(target);
    });

    stars.forEach(function (star) {
      var id = star.targetId;
      var target = map[id];
      if (!target) {
        target = { id: id, title: star.targetTitle || id || "未注明代表作", stars: [] };
        map[id] = target;
        list.push(target);
      } else if (star.targetTitle && !target.title) {
        target.title = star.targetTitle;
      }
      target.stars.push(star);
    });

    list.forEach(target => {
      target.defaultOutcome = target.stars.some(star => star.ledgerRow) ? "supported" : "all";
      layoutTarget(target);
    });
    return list;
  }

  function polar(radius, angle) {
    return {
      radius: radius,
      angle: angle,
      x: 0.5 + radius * 0.5 * Math.cos(angle),
      y: 0.5 + radius * 0.5 * Math.sin(angle)
    };
  }

  function layoutTarget(target) {
    var stars = target.stars;
    stars.sort(function (a, b) {
      if (a.scoreKnown !== b.scoreKnown) return a.scoreKnown ? -1 : 1;
      if (a.scoreKnown && a.priorityScore !== b.priorityScore) return b.priorityScore - a.priorityScore;
      return a.citingId.localeCompare(b.citingId);
    });
    var maxBonus = Math.max(0, ...stars.map(star => star.scoreContributions?.prestige || 0));
    target.knownCount = stars.filter(star => star.scoreKnown).length;
    stars.forEach(function (star, index) {
      var tied = index > 0 && stars[index - 1].priorityScore === star.priorityScore;
      star.rank = star.scoreKnown ? (tied ? stars[index - 1].rank : index + 1) : null;
      star.bonusShare = maxBonus ? (star.scoreContributions?.prestige || 0) / maxBonus : 0;
    });
  }

  // 每页按优先级从内向外分布，同分按论文 ID 稳定排列。
  function layoutPage(stars) {
    var known = stars.filter(star => star.scoreKnown);
    var unknown = stars.slice(known.length);
    var count = known.length;
    var rings = [[count, 0.6]];
    if (count > 12) rings = [[Math.round(count / 5), R_INNER], [Math.round(count / 2), 0.6], [count, R_OUTER]];
    else if (count > 5) rings = [[Math.round(count / 3), R_INNER], [count, R_OUTER]];
    var start = 0;
    rings.forEach(function ([end, radius], ring) {
      known.slice(start, end).forEach(function (star, i) {
        star.geometry = polar(radius, ANGLE_OFFSET + ring * 0.75 + i * 2 * Math.PI / (end - start));
      });
      start = end;
    });
    unknown.forEach(function (star, i) {
      star.geometry = polar(R_UNKNOWN, (i + 0.5) * 2 * Math.PI / unknown.length - Math.PI / 2);
    });
  }

  // 单类超过 50 篇时折叠为星群，其余论文直接显示。
  function layoutOverview(stars, byReason) {
    var groups = byReason ? GAP_NAMES : OVERVIEW_NAMES;
    var categories = Object.keys(groups).map(key => {
      var members = stars.filter(star => star.outcomes.includes(key));
      return {
        key,
        name: groups[key],
        count: members.length,
        members
      };
    }).filter(group => group.count);
    var clusters = categories.filter(group => group.count > 50);
    var individualStars = categories.filter(group => group.count <= 50).flatMap(group => group.members);
    var ringGroups = individualStars.length > 24
      ? [[Math.ceil(individualStars.length / 2), .4], [individualStars.length, .55]]
      : [[individualStars.length, .55]];
    var start = 0;
    ringGroups.forEach(function ([end, radius], ring) {
      individualStars.slice(start, end).forEach(function (star, index) {
        var angleStart = clusters.length === 1 ? -Math.PI / 2 + .45 : -Math.PI / 2 + ring * .24;
        var angleSpan = clusters.length === 1 ? 2 * Math.PI - .9 : 2 * Math.PI;
        star.geometry = polar(radius, angleStart + index * angleSpan / (end - start));
      });
      start = end;
    });
    clusters.forEach(function (cluster, index) {
      cluster.position = polar(.78, -Math.PI / 2 + index * 2 * Math.PI / clusters.length);
    });
    return {
      clusters,
      stars: individualStars,
      radii: [...(individualStars.length ? ringGroups.map(group => group[1]) : []), ...(clusters.length ? [.78] : [])]
    };
  }

  /* 筛选 */

  function currentTarget() {
    var id = state.filters.target;
    for (var index = 0; index < state.targets.length; index += 1) {
      if (state.targets[index].id === id) return state.targets[index];
    }
    return null;
  }

  function starByKey(key) {
    if (!key) return null;
    for (var index = 0; index < state.stars.length; index += 1) {
      if (state.stars[index].key === key) return state.stars[index];
    }
    return null;
  }

  // 性质与归因必须来自同一处证据，避免把合引评价算给另一处单篇提及。
  function selectedLabels(labels, scope, nature = state.filters.nature, attribution = state.filters.attribution) {
    if (attribution !== "all" && attribution !== scope) return [];
    if (nature === "all") return labels;
    return labels.filter(label => "label:" + label === nature);
  }

  function roleMatches(star, nature, attribution) {
    if (nature === "all" && attribution === "all") return true;
    return selectedLabels(star.confirmedLabels, "single", nature, attribution).length > 0 ||
      selectedLabels(star.groupLabels, "group", nature, attribution).length > 0;
  }

  function progressMatches(star, value) {
    return star.progress === value.slice(9);
  }

  function honorTitle(honor) {
    return honor.honor || "未注明荣誉名称";
  }

  function honorMatches(star, value) {
    if (value === "honor:any") return star.verifiedHonors.length > 0;
    if (value === "honor:none") return star.verifiedHonors.length === 0;
    if (value.indexOf("honor-title:") !== 0) return false;
    var title = value.slice(12);
    return star.verifiedHonors.some(function (honor) {
      return honorTitle(honor) === title;
    });
  }

  function screenMatches(star, value) {
    return String(star.screening ?? "missing") === value.slice(7);
  }

  function scholarMatches(star, value) {
    return String(star.scholar ?? "missing") === value.slice(8);
  }

  function handoffMatches(star, value) {
    return String(star.handoff ?? "missing") === value.slice(8);
  }

  function facetValueMatches(star, facet, value) {
    if (facet === "outcome") return star.outcomes.includes(value);
    if (facet === "nature") return roleMatches(star, value, state.filters.attribution);
    if (facet === "attribution") return roleMatches(star, state.filters.nature, value);
    if (facet === "progress") return progressMatches(star, value);
    if (facet === "honor") return honorMatches(star, value);
    if (facet === "screen") return screenMatches(star, value);
    if (facet === "scholar") return scholarMatches(star, value);
    if (facet === "handoff") return handoffMatches(star, value);
    return false;
  }

  function starMatches(star, skipFacet) {
    var filters = state.filters;
    if (filters.target !== null && star.targetId !== filters.target) return false;
    if (skipFacet !== "outcome" && filters.outcome !== "all" && !star.outcomes.includes(filters.outcome)) return false;
    if (skipFacet !== "nature" && skipFacet !== "attribution" &&
        !roleMatches(star, filters.nature, filters.attribution)) return false;
    var matches = Object.keys(FACET_CONTAINERS).every(function (facet) {
      if (facet === "nature" || facet === "attribution") return true;
      return facet === skipFacet || filters[facet] === "all" || facetValueMatches(star, facet, filters[facet]);
    });
    if (!matches) return false;
    if (filters.source === "formal" && star.pilot) return false;
    if (filters.source === "pilot" && !star.pilot) return false;
    if (filters.query && star.searchText.indexOf(filters.query) === -1) return false;
    return true;
  }

  function visibleStars() {
    var target = currentTarget();
    if (!target) return [];
    return target.stars.filter(function (star) { return starMatches(star, null); });
  }

  function facetCount(facet, value) {
    var target = currentTarget();
    if (!target) return 0;
    var count = 0;
    target.stars.forEach(function (star) {
      if (!starMatches(star, facet)) return;
      if (facetValueMatches(star, facet, value)) count += 1;
    });
    return count;
  }

  function isFiltered() {
    var filters = state.filters;
    return filters.outcome !== (currentTarget()?.defaultOutcome || "all") || Object.keys(FACET_CONTAINERS).some(key => filters[key] !== "all") ||
      filters.source !== "all" || !!filters.query;
  }

  function natureOptions() {
    return Object.keys(LABEL_NAMES).map(function (label) {
      return { value: "label:" + label, name: LABEL_NAMES[label] };
    });
  }

  function progressOptions(target) {
    var seen = {};
    target.stars.forEach(function (star) {
      seen[star.progress] = true;
    });

    var options = PROGRESS_DEFS.filter(function (def) {
      return seen[def.value];
    }).map(function (def) {
      return { value: "progress:" + def.value, name: def.name };
    });

    Object.keys(seen).sort().forEach(function (flag) {
      if (PROGRESS_NAMES[flag]) return;
      options.push({ value: "progress:" + flag, name: progressName(flag) });
    });
    return options;
  }

  function honorOptions(target) {
    var seen = {};
    var any = false;
    target.stars.forEach(function (star) {
      star.verifiedHonors.forEach(function (honor) { seen[honorTitle(honor)] = true; });
      if (star.verifiedHonors.length) any = true;
    });

    var options = [];
    if (any) options.push({ value: "honor:any", name: "有已核验头衔" });
    Object.keys(seen).sort().forEach(function (title) {
      options.push({ value: "honor-title:" + title, name: title });
    });
    if (target.stars.some(function (star) { return !star.verifiedHonors.length; })) {
      options.push({ value: "honor:none", name: "尚无已核验头衔" });
    }
    return options;
  }

  var ROUTES = {
    screen: { selected: "常规优先", outside_budget: "常规预算外", missing: "筛选状态未记录" },
    scholar: { true: "已列入重要学者线索", false: "未列入线索清单", missing: "未提供线索清单" },
    handoff: { true: "已列入全文交接", false: "未列入交接清单", missing: "未提供交接清单" }
  };

  function routeOptions(target, facet, field) {
    var present = new Set(target.stars.map(function (star) { return String(star[field] ?? "missing"); }));
    return Object.keys(ROUTES[facet]).filter(function (key) { return present.has(key); })
      .map(function (key) { return { value: facet + ":" + key, name: ROUTES[facet][key] }; });
  }

  /* 渲染：页头与筛选控件 */

  function optionNode(value, text, title) {
    var node = h("option", { text: text, attrs: { value: value } });
    if (title) node.title = title;
    return node;
  }

  function fillSelect(select, options) {
    select.textContent = "";
    options.forEach(function (option) {
      select.appendChild(optionNode(option.value, option.text, option.title));
    });
  }

  function renderTargetSelect() {
    var select = document.getElementById("control-target");
    select.parentElement.hidden = state.targets.length < 2;
    var options = state.targets.map(function (target) {
      return {
        value: target.id,
        text: target.title + (target.id ? "（" + target.id + "）" : "") + " · " +
          (target.retrieval?.status === "query_failed" ? "检索失败" : target.stars.length + " 篇")
      };
    });
    fillSelect(select, options);
    var overview = document.getElementById("overview-target");
    overview.parentElement.hidden = select.parentElement.hidden;
    fillSelect(overview, options);
    if (state.filters.target !== null) select.value = state.filters.target;
  }

  function renderFacet(containerId, facet, options) {
    var container = document.getElementById(containerId);
    container.textContent = "";

    if (!state.data) return;
    if (!options.length) {
      container.appendChild(h("p", { className: "facet-empty", text: "当前代表作没有可用选项。" }));
      return;
    }

    options.forEach(function (option) {
      var active = state.filters[facet] === option.value;
      container.appendChild(h("button", {
        className: "btn btn-sm facet-chip" + (active ? " facet-chip-active" : ""),
        attrs: {
          type: "button",
          "data-facet": facet,
          "data-value": option.value,
          "aria-pressed": active ? "true" : "false"
        }
      }, [
        h("span", { className: "facet-name", text: option.name }),
        h("span", { className: "facet-count", text: String(facetCount(facet, option.value)) })
      ]));
    });
  }

  function renderFacets() {
    var target = currentTarget();
    var outcomeSelect = document.getElementById("control-outcome");
    document.querySelector(".outcome-bar").hidden = !target?.stars.length;
    outcomeSelect.hidden = !target?.stars.length;
    var candidates = target ? target.stars.filter(star => starMatches(star, "outcome")) : [];
    var options = [{ value: "all", text: "快捷筛选", title: "全部引用结论" }];
    var counts = { all: candidates.length };
    for (var outcome of OUTCOMES) {
      var count = candidates.filter(star => star.outcomes.includes(outcome.key)).length;
      counts[outcome.key] = count;
      if (!count && outcome.key !== state.filters.outcome) continue;
      options.push({ value: outcome.key, text: outcome.short + " · " + count + " 篇", title: outcome.name });
    }
    fillSelect(outcomeSelect, options);
    outcomeSelect.value = state.filters.outcome;
    var active = state.filters.outcome;
    var groupKey = Object.hasOwn(GAP_NAMES, active) ? "gaps" : active;
    document.querySelectorAll(".outcome-bar button").forEach(button => {
      var key = button.dataset.value;
      button.setAttribute("aria-pressed", String(groupKey === key));
      button.querySelector("b").textContent = counts[key];
      button.hidden = !counts[key] && key !== "all" && key !== groupKey;
    });
    var legend = document.getElementById("plot-groups");
    legend.replaceChildren();
    var groups = groupKey === "gaps" ? GAP_NAMES : groupKey === "all" ? OVERVIEW_NAMES : {};
    for (var [key, name] of Object.entries(groups)) {
      if (!counts[key]) continue;
      legend.append(h("button", { attrs: {
        type: "button", "data-facet": "outcome", "data-value": key, "aria-pressed": String(active === key)
      } }, [h("span", { className: "mark mark-" + key }), name, h("b", { text: counts[key] })]));
    }
    legend.hidden = legend.childElementCount < 2 && active === groupKey;
    renderFacet(FACET_CONTAINERS.nature, "nature", target ? natureOptions() : []);
    renderFacet(FACET_CONTAINERS.attribution, "attribution", [
      { value: "single", name: "单独归因" }, { value: "group", name: "共同归因" }
    ]);
    renderFacet(FACET_CONTAINERS.progress, "progress", target ? progressOptions(target) : []);
    renderFacet(FACET_CONTAINERS.honor, "honor", target ? honorOptions(target) : []);
    renderFacet(FACET_CONTAINERS.screen, "screen", target ? routeOptions(target, "screen", "screening") : []);
    renderFacet(FACET_CONTAINERS.scholar, "scholar", target ? routeOptions(target, "scholar", "scholar") : []);
    renderFacet(FACET_CONTAINERS.handoff, "handoff", target ? routeOptions(target, "handoff", "handoff") : []);
  }

  function renderCitationOrbit(scope, mixed) {
    document.getElementById("overview-distribution").hidden = !scope.length;
    var rows = document.getElementById("overview-rows");
    var arcs = document.getElementById("overview-arcs");
    rows.replaceChildren();
    arcs.replaceChildren();
    if (!scope.length) return;

    var total = document.getElementById("overview-total");
    var unit = document.getElementById("overview-unit");
    var marker = document.getElementById("orbit-marker");
    var groups = [];
    var offset = 0;

    function highlight(active) {
      var count = active ? active.count : scope.length;
      total.textContent = count.toLocaleString("en-US");
      total.classList.toggle("wide", count >= 1000);
      total.parentElement.style.color = active ? active.tone : "";
      unit.textContent = active ? active.name : "有单篇证据";
      var marked = active || groups[0];
      marker.setAttribute("transform", "rotate(" + marked.midpoint + ")");
      marker.setAttribute("stroke", marked.tone);
      for (var group of groups) {
        group.row.classList.toggle("highlight", group === active);
        group.arc.classList.toggle("highlight", group === active);
      }
    }

    for (const [key, name] of Object.entries(STAR_STATUS_NAMES)) {
      var count = scope.filter(star => star.status === key).length;
      if (!count) continue;
      var share = count / scope.length * 100;
      var tone = "var(--" + key + ")";
      var angle = offset * 3.6 - 90;
      const row = h("a", { attrs: {
        href: "#analysis", "data-outcome": key, "data-source": mixed ? "formal" : "all"
      } }, [
        h("span", { text: name }),
        h("b", { text: count.toLocaleString("en-US") }), "篇",
        h("small", { text: share < .05 ? "<0.1%" : share.toFixed(1) + "%" })
      ]);
      row.style.setProperty("--tone", tone);
      rows.append(row);

      // 圆周按 100 等分。小类别按比例缩小留白，单一类别闭合成环。
      var gap = count === scope.length ? 0 : Math.min(.19, share * .12);
      var arc = document.createElementNS(SVG_NS, "g");
      arc.setAttribute("transform", "rotate(" + angle + ")");
      arc.setAttribute("stroke", tone);
      for (var [part, radius] of [["band", 119], ["echo", 104], ["hit", 119]]) {
        var ring = document.createElementNS(SVG_NS, "circle");
        ring.setAttribute("class", part);
        ring.setAttribute("r", radius);
        ring.setAttribute("pathLength", 100);
        var inset = part === "hit" ? 0 : gap;
        ring.setAttribute("stroke-dasharray", (share - 2 * inset) + " 100");
        ring.setAttribute("stroke-dashoffset", -inset);
        arc.append(ring);
      }
      arcs.append(arc);
      const group = { row, arc, count, name, tone, midpoint: angle + share * 1.8 };
      groups.push(group);
      row.onmouseenter = row.onfocus = arc.onmouseenter = () => highlight(group);
      row.onmouseleave = row.onblur = arc.onmouseleave = () => highlight(null);
      arc.onclick = () => row.click();
      offset += share;
    }
    highlight(null);
  }

  function reasonBreakdown(stars) {
    var reasons = new Map();
    for (var star of stars) {
      var reason = star.ledgerRow ? star.ledgerRow.unknown_reason || progressName(star.progress) : citationRole(star);
      if (star.ledgerRow && !star.ledgerRow.unknown_reason && star.hasGroup && !star.confirmedLabels.length) reason = "仅合引";
      reasons.set(reason, (reasons.get(reason) || 0) + 1);
    }
    return Array.from(reasons, ([name, count]) => name + " " + count + " 篇").join(" · ");
  }

  function renderOverview(target, scope, supported, coverageText, headline, mixed) {
    document.getElementById("overview-target").value = target.id;
    var title = document.getElementById("overview-title");
    title.textContent = target.title;
    title.classList.toggle("long-title", target.title.length > 25);
    var result = document.getElementById("overview-result");
    result.textContent = headline;
    result.classList.toggle("positive", scope.some(star => star.outcome === "positive"));
    document.getElementById("overview-source").textContent = document.getElementById("source-tag").textContent;
    document.getElementById("overview-located").textContent = coverageText || emptyTargetMessage(target);
    var explore = document.getElementById("overview-explore");
    explore.dataset.outcome = scope.length && !supported.length ? "gaps" : target.defaultOutcome;
    explore.textContent = explore.dataset.outcome === "gaps" ? "查看核查记录 →" : "探索星图 →";
    explore.dataset.source = mixed ? "formal" : "all";
    renderCitationOrbit(supported, mixed);
    var gaps = scope.filter(star => star.outcomes.includes("gaps"));
    var details = document.getElementById("review-gaps");
    details.open = false;
    details.hidden = !gaps.length;
    details.querySelector("summary").textContent = "核查详情 · " + gaps.length + " 篇暂缺单篇证据";
    details.querySelector("span").textContent = reasonBreakdown(gaps);
    details.querySelector("a").dataset.source = explore.dataset.source;
    var ecosystem = document.getElementById("overview-ecosystem");
    var related = (state.data.ecosystem || []).filter(record =>
      !record.exclusion_reason && normalizeWorkId(record.target_work_id) === target.id);
    ecosystem.hidden = !related.length;
    if (related.length) {
      ecosystem.textContent = "论文之外的影响 · " + related.length + " 条 ↓";
      ecosystem.dataset.jump = related[0].ecosystem_evidence_id;
      ecosystem.href = "#" + ecosystem.dataset.jump;
    }
    var report = document.getElementById("report-link");
    if (report) {
      var link = document.getElementById("overview-report");
      link.hidden = false;
      link.href = report.href;
    }
  }

  function renderHeader() {
    var titleNode = document.getElementById("target-title");
    var countsNode = document.getElementById("target-counts");
    var tagNode = document.getElementById("source-tag");
    var target = currentTarget();

    titleNode.textContent = target ? target.title : "";
    countsNode.textContent = "";
    document.getElementById("overview").hidden = !target;

    if (!target) {
      tagNode.hidden = true;
      tagNode.textContent = "";
      return;
    }

    var total = target.stars.length;
    var report = document.getElementById("report-link");
    if (report && target.retrieval && state.targets.length > 1) {
      report.href = "../report.html#work-" + encodeURIComponent(target.id);
    }
    document.getElementById("target-position").textContent =
      "切换代表作 " + (state.targets.indexOf(target) + 1) + " / " + state.targets.length;
    var pilotCount = target.stars.filter(star => star.pilot).length;
    var mixed = pilotCount > 0 && pilotCount < total;
    var candidates = mixed ? target.stars.filter(star => !star.pilot) : target.stars;
    var scope = candidates.filter(star => star.ledgerRow);
    var located = scope.filter(star => star.ledgerRow.body_context_located ?? (star.occurrences.length > 0)).length;
    var supported = scope.filter(star => star.outcomes.includes("supported"));
    var pool = target.retrieval?.unique_count;
    var coverageText = total ? (pool == null ? "候选 " + candidates.length : "去重候选 " + pool) +
      " · 纳入核查 " + scope.length + " · 有单篇证据 " + supported.length : "";
    var positives = scope.filter(star => star.outcome === "positive");
    var positive = positives.length;
    var overlap = positives.filter(star => overlapLabels(star.ledgerRow)?.length).length;
    var headline = "暂无引用候选";
    if (target.retrieval?.status === "query_failed") {
      headline = "引用检索失败";
      countsNode.textContent = "引用检索失败 · " + target.retrieval.error;
    } else if (total) {
      if (positive) {
        headline = positive + " 篇正向引用";
        countsNode.append(h("strong", { text: positive + " 篇有正向影响证据" }));
        if (overlap) {
          headline += "（" + overlap + " 篇有原作作者参与）";
          countsNode.append("其中 " + overlap + " 篇有原作作者参与");
        }
      } else if (!scope.length) {
        headline = "等待正文核查";
      } else if (!located) {
        headline = "正文引用未定位";
        countsNode.append("尚未定位到正文引用");
      } else if (scope.filter(star => star.hasGroup && !star.confirmedLabels.length).length === located) {
        headline = "仅有共同归因";
        countsNode.append(h("strong", { className: "ambiguous-result", text: "合引暂无法单独归因" }));
      } else {
        headline = "尚未确认正向影响";
        countsNode.append(headline);
      }
      countsNode.append(h("span", { text: coverageText }));
    }

    tagNode.hidden = false;
    if (!pilotCount) {
      tagNode.className = "tag tag-formal";
      var coverage = state.data.coverage;
      tagNode.textContent = coverage?.dsh?.scholar || coverage?.selection?.scholar_name || "正式检索";
      if (coverage?.dsh && !coverage.provenance.evidence_input) tagNode.textContent += " · 检索预览";
    } else {
      tagNode.className = "tag tag-pilot";
      tagNode.textContent = pilotCount === total
        ? tagNode.dataset.pilotLabel || "练习样例 · 不计入正式统计"
        : "含练习样例 " + pilotCount + " / " + total + " · 不计入正式统计";
    }
    renderOverview(target, scope, supported, coverageText, headline, mixed);
  }

  function renderCore() {
    var core = document.getElementById("atlas-core");
    var label = document.getElementById("atlas-core-label");
    var target = currentTarget();

    if (!target) {
      label.textContent = "";
      core.setAttribute("aria-label", "目标代表作");
      return;
    }

    label.textContent = "代表作";
    core.setAttribute("aria-label", "查看代表作引用分布：" + target.title);
  }

  document.getElementById("atlas-core").addEventListener("click", function () {
    var target = currentTarget();
    var stars = visibleStars();
    var dialog = document.getElementById("work-summary");
    var chart = document.getElementById("summary-chart");
    document.getElementById("summary-title").textContent = target.title;
    var selection = document.getElementById("summary-selection");
    selection.open = false;
    selection.hidden = !target.retrieval?.model_selection_reason;
    selection.querySelector("p").textContent = target.retrieval?.model_selection_reason || "";
    var source = stars.some(star => star.pilot) ? "（含练习样例）" : "";
    var multiple = stars.some(star => star.confirmedLabels.length + star.groupLabels.length > 1);
    var overlap = stars.filter(star => star.outcome === "positive" && overlapLabels(star.ledgerRow)?.length).length;
    document.getElementById("summary-scope").textContent =
      "当前 " + stars.length + " 篇" + source + (multiple ? " · 同一篇可以有多种引用用途" : "") +
      (overlap ? " · 正向引用中有 " + overlap + " 篇由原作作者参与撰写" : "");
    chart.replaceChildren();

    function addBar(name, facet, value, tone, scope) {
      var matches = stars.filter(star => scope ? roleMatches(star, value, scope) : facetValueMatches(star, facet, value));
      if (!matches.length) return;
      var bar = h("button", { attrs: { type: "button", "data-value": tone } }, [
        name, h("progress", { attrs: { max: stars.length, value: matches.length, "aria-hidden": true } }),
        h("b", { text: matches.length + " 篇" }), "›"
      ]);
      bar.addEventListener("click", function (event) {
        event.stopPropagation();
        dialog.close();
        state.filters[facet] = value;
        if (scope) state.filters.attribution = scope;
        applyFilters();
        selectStar(document.querySelector("#atlas-list [data-star-key]").dataset.starKey, "stars");
      });
      chart.appendChild(bar);
    }

    for (var scope of ["single", "group"]) {
      if (state.filters.attribution !== "all" && state.filters.attribution !== scope) continue;
      for (var [label, name] of Object.entries(LABEL_NAMES)) {
        if (state.filters.nature !== "all" && state.filters.nature !== "label:" + label) continue;
        var collective = scope === "group";
        var tone = collective ? "collective" : POSITIVE_LABELS.includes(label) ? "positive" : "context";
        addBar((collective ? "合引 · " : "") + name, "nature", "label:" + label, tone, scope);
      }
    }
    addBar("证据不足", "outcome", "insufficient", "insufficient");
    addBar("尚未核查", "outcome", "unreviewed", "unreviewed");
    var link = document.getElementById("summary-report");
    link.hidden = !target.retrieval || !document.getElementById("report-link");
    link.href = "../report.html#work-" + encodeURIComponent(target.id);
    var related = document.querySelectorAll(".eco[data-work='" + CSS.escape(target.id) + "']");
    var ecoLink = document.getElementById("summary-ecosystem");
    ecoLink.hidden = !related.length;
    if (related.length) {
      ecoLink.dataset.jump = related[0].id;
      ecoLink.href = "#" + ecoLink.dataset.jump;
      ecoLink.textContent = "论文之外的影响 · " + related.length + " 条 ↓";
    }
    dialog.showModal();
  });

  /* 渲染：图谱 */

  function renderGuides(hasUnknown, radii) {
    var svg = document.getElementById("atlas-guides");
    svg.textContent = "";

    var defs = [
      { radius: R_INNER, className: "guide" },
      { radius: 0.6, className: "guide guide-mid" },
      { radius: 0.87, className: "guide guide-ticks" },
      { radius: R_OUTER, className: "guide guide-major" }
    ];
    if (radii) defs = [{ radius: radii[0], className: "guide guide-overview" }];
    else if (hasUnknown) defs.push({ radius: R_UNKNOWN, className: "guide guide-unknown" });

    defs.forEach(function (def) {
      var circle = document.createElementNS(SVG_NS, "circle");
      circle.setAttribute("cx", "50");
      circle.setAttribute("cy", "50");
      circle.setAttribute("r", (def.radius * 50).toFixed(2));
      circle.setAttribute("class", def.className);
      if (def.className === "guide guide-ticks") circle.setAttribute("pathLength", "126");
      svg.appendChild(circle);
    });
  }

  function renderSpokes(visible) {
    var svg = document.getElementById("atlas-spokes");
    svg.textContent = "";

    visible.forEach(function (star) {
      var line = document.createElementNS(SVG_NS, "line");
      line.setAttribute("x1", "50");
      line.setAttribute("y1", "50");
      line.setAttribute("x2", (star.geometry.x * 100).toFixed(3));
      line.setAttribute("y2", (star.geometry.y * 100).toFixed(3));
      line.setAttribute("class", "spoke spoke-" + star.status);
      line.setAttribute("data-star-key", star.key);
      svg.appendChild(line);
    });
  }

  function starAriaLabel(star) {
    var parts = [
      "引用论文：" + (star.citingTitle || star.citingId || "未命名"),
      "状态：" + STAR_STATUS_NAMES[star.status],
      "核查进度：" + progressName(star.progress),
      star.scoreKnown ? "核查优先级第 " + star.rank + " 位，分值 " + formatScore(star.priorityScore) : "优先级分值未知",
      star.sourceLabel
    ];
    if (star.confirmedLabels.length) {
      parts.push("已确认引用性质：" + star.confirmedLabels.map(function (label) { return LABEL_NAMES[label]; }).join("、"));
    }
    if (star.groupLabels.length) parts.push("共同归因：" + star.groupLabels.map(label => LABEL_NAMES[label]).join("、"));
    if (star.verifiedHonors.length) parts.push("含已核验荣誉 " + star.verifiedHonors.length + " 项");
    return parts.join("；");
  }

  function starNode(star, overview, byReason) {
    var tone = overview && star.gap ? (byReason ? star.gap : "gaps") : star.status;
    var classes = ["node", "node-" + tone];
    if (star.pilot) classes.push("node-pilot");
    if (star.verifiedHonors.length) classes.push("node-honor");

    var node = h("button", {
      className: classes.join(" "),
      attrs: {
        type: "button",
        "data-star-key": star.key,
        "data-status": star.status,
        "data-pilot": star.pilot ? "true" : "false",
        "data-honor": star.verifiedHonors.length ? "true" : "false",
        "data-rank": star.rank === null ? "" : String(star.rank),
        "data-score": star.scoreKnown ? String(star.priorityScore) : "",
        "aria-pressed": state.selectedKey === star.key ? "true" : "false",
        "aria-label": starAriaLabel(star),
        style: "left:" + (star.geometry.x * 100).toFixed(3) + "%;top:" + (star.geometry.y * 100).toFixed(3) + "%"
      }
    }, [h("span", { className: "node-mark", attrs: { "aria-hidden": "true" } })]);

    node.style.setProperty("--bonus", star.bonusShare);
    if (star.verifiedHonors.length) {
      node.appendChild(h("span", { className: "node-ring", attrs: { "aria-hidden": "true" } }));
    }
    return node;
  }

  function labelCandidates(visible) {
    var reviewed = visible.filter(star => star.ledgerRow || star.verifiedHonors.length);
    var limit = visible.length > LABEL_COUNT ? 3 : LABEL_COUNT;
    if (window.matchMedia(NARROW_QUERY).matches && currentTarget().stars.length > LABEL_COUNT) limit = LABEL_COUNT_NARROW;
    return (reviewed.length ? reviewed : visible)
      .filter(function (star) { return star.ledgerRow || briefTitle(star.citingTitle); })
      .sort(function (a, b) { return (a.rank ?? Infinity) - (b.rank ?? Infinity); })
      .slice(0, limit);
  }

  function citationRole(star) {
    if (star.deferredReason) return "预检暂缓";
    if (!star.ledgerRow) return star.handoff === false ? "未纳入核查" : "尚未核查";
    var single = selectedLabels(star.confirmedLabels, "single");
    var group = selectedLabels(star.groupLabels, "group");
    var labels = single.length ? single : group;
    if (!labels.length) return star.ledgerRow.unknown_reason || progressName(star.progress);
    if (star.status === "partial") return "部分核实 · " + LABEL_NAMES[labels[0]];
    if (star.outcomes.includes("resource_only") && star.confirmedLabels.length === 1) return "仅资源复用";
    var primary = labels.find(label => label !== "background_mention") || labels[0];
    return (single.length ? "" : "合引 · ") + LABEL_NAMES[primary];
  }

  function renderLabels(visible) {
    var container = document.getElementById("atlas-labels");
    container.textContent = "";

    var compact = visible.length > LABEL_COUNT;
    labelCandidates(visible).forEach(function (star) {
      var title = compact || !star.ledgerRow ? briefTitle(star.citingTitle) : citationRole(star);
      var honor = !compact && star.verifiedHonors[0];
      var details = !compact && [star.authors[0], yearText(star)].filter(Boolean).join(" · ");
      container.appendChild(h("span", {
        className: "node-label label-" + star.status,
        attrs: { "data-star-key": star.key }
      }, [
        h("span", { text: title }),
        honor ? h("small", { className: "label-honor", text: honorTitle(honor) }) :
          details ? h("small", { text: details }) : null
      ]));
    });

    positionLabels();
  }

  function coreRect() {
    var core = document.getElementById("atlas-core");
    if (!core || !core.offsetWidth) return null;
    return {
      x: core.offsetLeft - core.offsetWidth / 2,
      y: core.offsetTop - core.offsetHeight / 2,
      w: core.offsetWidth,
      h: core.offsetHeight
    };
  }

  function placeLabelRect(size, margin, star, width, height, placed, core) {
    var pad = 6;
    var gap = size < 380 ? 18 : 25;
    var cx = star.geometry.x * size;
    var cy = star.geometry.y * size;

    var candidates = [
      [cx + gap, cy - height / 2],
      [cx - gap - width, cy - height / 2],
      [cx - width / 2, cy - gap - height],
      [cx - width / 2, cy + gap],
      [cx + gap, cy - gap - height],
      [cx - gap - width, cy - gap - height],
      [cx + gap, cy + gap],
      [cx - gap - width, cy + gap]
    ];

    if (cx < size / 2) [candidates[0], candidates[1]] = [candidates[1], candidates[0]];
    for (const [left, top] of candidates) {
      const x = clamp(left, pad - margin, size + margin - width - pad);
      const y = clamp(top, pad, size - height - pad);
      if (core && overlaps(x, y, width, height, core.x, core.y, core.w, core.h)) continue;
      if (placed.some(rect => overlaps(x, y, width, height, rect.x, rect.y, rect.w, rect.h))) continue;
      return { x, y, w: width, h: height };
    }
    return null;
  }

  function positionLabels() {
    var field = document.getElementById("atlas-field");
    var container = document.getElementById("atlas-labels");
    if (!field || !container) return;

    var size = field.clientWidth;
    if (!size) return;

    var margin = (field.parentElement.clientWidth - size) / 2;
    var core = coreRect();
    var placed = Array.from(field.querySelectorAll(".node"), node => {
      var radius = node.offsetWidth / 2 + 4;
      return { x: node.offsetLeft - radius, y: node.offsetTop - radius, w: radius * 2, h: radius * 2 };
    });
    var labels = container.querySelectorAll(".node-label");

    Array.prototype.forEach.call(labels, function (label) {
      var star = starByKey(label.getAttribute("data-star-key"));
      if (!star || !star.geometry) return;
      label.hidden = false;
      var width = label.offsetWidth;
      var height = label.offsetHeight;
      if (!width || !height) return;
      var spot = placeLabelRect(size, margin, star, width, height, placed, core);
      label.hidden = !spot;
      if (!spot) return;
      label.style.left = spot.x.toFixed(1) + "px";
      label.style.top = spot.y.toFixed(1) + "px";
      placed.push(spot);
    });
  }

  function showCanvasEmpty(message) {
    var empty = document.getElementById("atlas-empty");
    empty.hidden = false;
    empty.textContent = message;
  }

  function renderPlot() {
    var container = document.getElementById("atlas-stars");
    var empty = document.getElementById("atlas-empty");
    container.textContent = "";
    document.getElementById("atlas-labels").textContent = "";
    empty.hidden = true;
    state.hoverKey = null;
    state.hoverScope = null;
    hideTip();

    var target = currentTarget();
    var matches = visibleStars();
    var outcome = state.filters.outcome;
    var byReason = outcome === "gaps";
    var overview = matches.length > 0 && (byReason || outcome === "all");
    var size = window.matchMedia(NARROW_QUERY).matches ? 12 : 24;
    var selected = matches.findIndex(star => star.key === state.selectedKey);
    if (selected >= 0) state.plotPage = Math.floor(selected / size);
    if (overview || state.plotPage * size >= matches.length) state.plotPage = 0;
    var start = state.plotPage * size;
    var visible = overview ? matches : matches.slice(start, start + size);
    var overviewLayout = overview ? layoutOverview(visible, byReason) : null;
    if (!overview) layoutPage(visible);
    container.classList.toggle("overview-stars", overview);
    document.getElementById("plot-pages").hidden = overview || matches.length <= size;
    document.getElementById("plot-range").textContent = (start + 1) + "–" + (start + visible.length) + " / " + matches.length;
    document.getElementById("plot-prev").disabled = !start;
    document.getElementById("plot-next").disabled = start + size >= matches.length;
    var hasUnknown = visible.some(function (star) { return !star.scoreKnown; });
    var hint = "点击中心查看引用分布，点击星群展开论文";
    if (!overview && visible.some(star => star.scoreKnown)) hint = "按核查优先级由内向外排列";
    if (state.filters.nature !== "all") hint = "当前用途 · " + LABEL_NAMES[state.filters.nature.slice(6)];
    if (overview) {
      hint = byReason ? "待核实论文按原因显示" : "单类超过 50 篇时收拢为星群";
    } else if (["unknown", "insufficient", "unreviewed"].includes(state.filters.outcome) && visible.length) {
      hint = reasonBreakdown(matches);
    }
    document.querySelector(".legend-note").textContent = overview
      ? hint + " · 点击星群查看逐篇记录。"
      : "每页从内向外按核查优先级排列，同分依论文编号排序。星点大小反映作者声望加分。";
    document.querySelector(".legend-list").hidden = false;
    document.querySelector(".plot-foot").textContent = hint;

    renderCore();
    document.getElementById("atlas-core").hidden = !visible.length;
    renderGuides(hasUnknown, overview ? overviewLayout.radii : null);
    renderSpokes(overview ? [] : visible);

    var mixed = !!target &&
      target.stars.some(function (star) { return star.pilot; }) &&
      target.stars.some(function (star) { return !star.pilot; });
    container.setAttribute("data-pilot-mixed", mixed ? "true" : "false");

    if (!state.data) {
      showCanvasEmpty("尚未加载数据文件。");
    } else if (!target) {
      showCanvasEmpty("数据中没有可展示的论文对。");
    } else if (!target.stars.length) {
      showCanvasEmpty(emptyTargetMessage(target));
      document.querySelector(".plot-foot").textContent = "";
    } else if (!visible.length) {
      showCanvasEmpty(isFiltered() ? "当前筛选没有匹配的论文，请调整筛选条件。" : "暂无可单独归因的证据，请查看「待核实」中的核查记录。");
      document.querySelector(".plot-foot").textContent = "";
    } else {
      if (overview) {
        overviewLayout.stars.forEach(function (star) { container.appendChild(starNode(star)); });
        renderLabels(overviewLayout.stars);
        overviewLayout.clusters.forEach(function (cluster) {
          var size = Math.min(82, Math.round(58 + Math.sqrt(cluster.count / 148) * 22));
          var node = h("button", { className: "cluster-node cluster-" + cluster.key, attrs: {
            type: "button", "data-facet": "outcome", "data-value": cluster.key,
            "aria-label": cluster.name + "，" + cluster.count + " 篇，点击展开"
          } }, [h("b", { text: cluster.count }), h("span", { text: cluster.name })]);
          node.style.left = (cluster.position.x * 100).toFixed(3) + "%";
          node.style.top = (cluster.position.y * 100).toFixed(3) + "%";
          node.style.setProperty("--cluster-size", size + "px");
          container.appendChild(node);
        });
      } else {
        visible.forEach(function (star) { container.appendChild(starNode(star)); });
        renderLabels(visible);
      }
    }

    syncHighlight();
  }

  /* 悬停与选中联动 */

  function toggleClass(nodes, className, key) {
    Array.prototype.forEach.call(nodes, function (node) {
      node.classList.toggle(className, node.getAttribute("data-star-key") === key);
    });
  }

  function syncHighlight() {
    var key = state.selectedKey;
    var hover = state.hoverKey;

    toggleClass(document.querySelectorAll("#atlas-stars [data-star-key]"), "is-active", key);
    toggleClass(document.querySelectorAll("#atlas-spokes [data-star-key]"), "is-active", key);
    toggleClass(document.querySelectorAll("#atlas-labels [data-star-key]"), "is-active", key);
    toggleClass(document.querySelectorAll("#atlas-stars [data-star-key]"), "is-hover", hover);
    toggleClass(document.querySelectorAll("#atlas-spokes [data-star-key]"), "is-hover", hover);
    toggleClass(document.querySelectorAll("#atlas-list [data-star-key]"), "is-hover", hover);
    toggleClass(document.querySelectorAll("#atlas-labels [data-star-key]"), "is-hover", hover);

    var field = document.getElementById("atlas-field");
    field.setAttribute("data-hover", String(!!field.querySelector(".node.is-hover, .node.is-active")));
  }

  function tipMeta(star) {
    var parts = [];
    var year = yearText(star);
    if (year) parts.push(year);
    parts.push(star.rank === null ? "分值未知" : "优先级 #" + star.rank);
    parts.push(citationRole(star));
    return parts.join(" · ");
  }

  function positionTip(star) {
    var tip = document.getElementById("atlas-tip");
    var field = document.getElementById("atlas-field");
    if (!tip || !field) return;

    var size = field.clientWidth;
    if (!size) return;

    var width = tip.offsetWidth;
    var height = tip.offsetHeight;
    var cx = star.geometry.x * size;
    var cy = star.geometry.y * size;
    var above = cy - 18 - height;
    var top = above < 4 ? cy + 18 : above;
    var left = clamp(cx - width / 2, 4, Math.max(4, size - width - 4));

    tip.style.left = left.toFixed(1) + "px";
    tip.style.top = top.toFixed(1) + "px";
  }

  function showTip(star) {
    var tip = document.getElementById("atlas-tip");
    if (!tip || !star || !star.geometry) return;

    tip.textContent = "";
    tip.appendChild(h("span", { className: "tip-title", text: star.citingTitle || star.citingId || "未命名引用论文" }));
    tip.appendChild(h("span", { className: "tip-meta", text: tipMeta(star) }));
    tip.hidden = false;
    positionTip(star);
  }

  function hideTip() {
    var tip = document.getElementById("atlas-tip");
    if (tip) tip.hidden = true;
  }

  function setHover(key, scope) {
    if (state.hoverKey === key && state.hoverScope === scope) return;
    state.hoverKey = key;
    state.hoverScope = scope;
    syncHighlight();

    var star = key ? starByKey(key) : null;
    if (star && scope === "stars" && key !== state.selectedKey) showTip(star);
    else hideTip();
  }

  /* 渲染：论文抽屉 */

  function timingText(timing) {
    if (timing === null || timing === undefined || timing === "") return "获奖时点未记录";
    if (Object.prototype.hasOwnProperty.call(TIMING_NAMES, timing)) return TIMING_NAMES[timing];
    return timing + "（未登记取值）";
  }

  function honorNode(honor, pilot) {
    var record = honor.raw;
    if (pilot && record.simulated) {
      return h("li", { className: "honor" }, [
        h("p", { className: "honor-title", text: honor.name + " · " + honorTitle(honor) }),
        h("p", { className: "honor-meta", text: "身份来自课堂虚构示例" })
      ]);
    }
    var identity = { orcid: "ORCID", openalex_id: "OpenAlex ID" }[record.matched_by];
    var date = record.award_date || (honor.award_year && honor.award_year + " 年");
    var info = [date, timingText(honor.timing), identity && "署名匹配方式为 " + identity].filter(Boolean);
    var excerpt = record.source_excerpt || record.source_excerpts?.join(" · ") || record.source_headline;
    var decision = record.source_decision;
    var source = record.page_number ? "身份来源 · 第 " + record.page_number + " 页 ↗" : "身份来源 ↗";
    return h("li", { className: "honor" }, [
      h("p", { className: "honor-title", text: [honor.name, honorTitle(honor)].filter(Boolean).join(" · ") }),
      honor.verified ? h("details", {}, [
        h("summary", { text: "查看核验依据" }),
        h("p", { className: "honor-meta", text: info.join(" · ") }),
        excerpt ? h("blockquote", { className: "excerpt", text: excerpt }) : null,
        decision?.model_reason ? h("p", { text: "智能体选取理由 · " + decision.model_reason }) : null,
        decision?.selected_block_ids ? h("p", { className: "honor-meta", text: "选中原文段落 · " + decision.selected_block_ids.join("、") }) : null,
        linkNode(honor.source_url, source)
      ]) : h("span", { text: "身份来源未核实" })
    ]);
  }

  function fulltextReadText(status) {
    if (status === null || status === undefined || status === "") return "未记录全文状态";
    return FULLTEXT_READ_TEXT[status] || "未读取正文：" + status;
  }

  var TRACE_FIELDS = [
    { key: "trigger", name: "触发" },
    { key: "action", name: "动作" },
    { key: "reason", name: "理由" },
    { key: "result", name: "结果" }
  ];

  function hasText(value) {
    return typeof value === "string" && value.trim() !== "";
  }

  function traceSteps(row) {
    if (!row || !Array.isArray(row.decision_trace)) return [];
    return row.decision_trace.filter(function (step) {
      return step && typeof step === "object" && TRACE_FIELDS.some(function (field) {
        return hasText(step[field.key]);
      });
    });
  }

  function traceSection(row) {
    var steps = traceSteps(row);
    if (!steps.length) return null;
    var markers = rowMarkers(row);

    return h("details", { className: "drawer-details trace-details" }, [
      h("summary", { text: "核查过程 · " + steps.length + " 步" }),
      h("ol", { className: "trace-list" }, steps.map(function (step, index) {
        var fields = TRACE_FIELDS.filter(function (field) {
          return hasText(step[field.key]);
        }).map(function (field) {
          return h("div", { className: "trace-field" }, [
            h("span", { className: "trace-key", text: field.name }),
            h("span", { className: "trace-value" }, markedNodes(step[field.key], markers))
          ]);
        });
        return h("li", { className: "trace-step" }, [
          h("p", { className: "trace-index", text: "第 " + (index + 1) + " 步" })
        ].concat(fields));
      }))
    ]);
  }

  function correctionItems(row) {
    if (!row || !Array.isArray(row.manual_corrections)) return [];
    return row.manual_corrections.filter(function (item) {
      if (typeof item === "string") return item.trim() !== "";
      return !!item && typeof item === "object";
    });
  }

  function correctionSection(row) {
    var items = correctionItems(row);
    if (!items.length) return null;
    var markers = rowMarkers(row);

    return h("details", { className: "drawer-details correction-details" }, [
      h("summary", { text: "人工更正 · " + items.length + " 条" }),
      h("ul", { className: "correction-list" }, items.map(function (item) {
        var reason = typeof item === "string" ? item : item.reason;
        return h("li", { className: "correction" }, [
          h("p", { className: "trace-key", text: "更正理由" }),
          hasText(reason)
            ? h("p", { className: "correction-reason" }, markedNodes(reason, markers))
            : h("p", { className: "correction-reason correction-empty", text: "未记录更正理由" })
        ]);
      }))
    ]);
  }

  function referenceExcerptDetails(reference) {
    if (!hasText(reference.excerpt)) return null;
    var marker = reference.citation_marker || reference.marker;
    var summary = "参考文献原文片段";
    if (hasText(marker)) summary += " · 匹配条目 " + marker.trim();

    return h("details", { className: "drawer-details reference-details" }, [
      h("summary", { text: summary }),
      h("blockquote", { className: "excerpt reference-excerpt" }, markedNodes(reference.excerpt, [marker]))
    ]);
  }

  function evidenceSection(star) {
    var children = [h("h3", { className: "drawer-subtitle", text: "正文证据" })];
    var audit = star.ledgerRow?.pdf_audit;
    if (audit?.message) {
      children.push(h("p", { className: "note note-ambiguous", text: audit.message }));
    }

    if (star.groupLabels.length) {
      children.push(h("p", { className: "group-note", text: "共同归因仅适用于整组论文，未计入单篇正向影响。" }));
    }
    if (star.progress === "located_pending_review" || star.progress === "partial") {
      children.push(h("p", { className: "note", text: "仍有引文待核查，仅统计已确认的片段。" }));
    }
    if (!star.ledgerRow) {
      var note = star.handoff === false ? "这篇论文未纳入本轮全文核查。" : "这篇论文尚无正文核查记录。";
      if (star.deferredReason) note = star.deferredReason + "，本轮暂缓判读。";
      children.push(h("p", { className: "note note-empty", text: note }));
    } else if (!star.occurrences.length) {
      var fulltext = star.ledgerRow.fulltext || {};
      var reason = fulltext.failure_reason || fulltext.reason || fulltext.error;
      children.push(h("p", { className: "note note-empty", text:
        progressName(star.progress) + "，用途未知。" + (reason || "") }));
    } else {
      var hits = star.occurrences;
      if (state.filters.nature !== "all" || state.filters.attribution !== "all") {
        var matches = hit => selectedLabels(occurrenceConfirmedLabels(star.ledgerRow, hit), "single").length > 0 ||
          selectedLabels(hit.group_labels || [], "group").length > 0;
        hits = hits.slice().sort((a, b) => Number(matches(b)) - Number(matches(a)));
      }
      children.push(h("ol", { className: "occurrence-list" }, hits.map(function (occurrence) {
        return citationStrip(star.ledgerRow, occurrence, true);
      })));
    }

    [traceSection(star.ledgerRow), correctionSection(star.ledgerRow)].forEach(function (node) {
      if (node) children.push(node);
    });

    return h("section", { className: "drawer-section" }, children);
  }

  function attributionSection(row) {
    if (!row) return null;
    var reference = row.reference_match || {};
    var overlap = overlapLabels(row);
    var hasOverlap = Array.isArray(overlap);

    var children = [
      h("h3", { className: "drawer-subtitle", text: "归因与参考文献" }),
      h("dl", { className: "field-list detail-fields" }, [
        fieldRow("参与引用论文的原作作者", h("span", {
          className: hasOverlap && overlap.length ? "overlap overlap-yes" : "overlap",
          text: !hasOverlap ? "未记录" : overlap.length ? describe(overlap) : "未匹配到共同作者"
        })),
        ...(row.citation_relations?.some(item => item.needs_version_check)
          ? [fieldRow("版本核查", h("span", { text: "检索阶段标记了版本疑点" }))] : []),
        fieldRow("参考文献标记", h("span", { className: "mono", text: describe(reference.marker || reference.citation_marker) })),
        fieldRow("参考文献位置", h("span", { className: "mono", text: locatorText(reference.locator || reference.page) }))
      ])
    ];

    children.push(pdfCheckNode(row.pdf_audit, row.pdf_audit?.reference));
    var excerpt = referenceExcerptDetails(reference);
    if (excerpt) children.push(excerpt);

    return h("section", { className: "drawer-section" }, children);
  }

  function screeningSection(star) {
    return h("details", { className: "drawer-details" }, [
      h("summary", { text: "检索筛选与交接" }),
      h("dl", { className: "field-list detail-fields" }, [
        fieldRow("阅读优先级", h("span", { text: ROUTES.screen[star.screening ?? "missing"] })),
        fieldRow("重要学者线索", h("span", { text: ROUTES.scholar[star.scholar ?? "missing"] })),
        fieldRow("全文交接", h("span", { text: ROUTES.handoff[star.handoff ?? "missing"] }))
      ])
    ]);
  }

  function honorSection(star) {
    return h("section", { className: "drawer-section" }, [
      h("h3", { className: "drawer-subtitle", text: "署名作者与头衔" }),
      h("ul", { className: "honor-list" }, star.honors.map(honor => honorNode(honor, star.pilot)))
    ]);
  }

  function scoreDetails(star) {
    var target = currentTarget();
    var rows = [
      fieldRow("检索分值", h("span", { className: "detail-score", text: star.scoreKnown ? formatScore(star.priorityScore) : "未知" })),
      fieldRow("核查优先级次序", h("span", {
        text: star.rank === null || !target
          ? "不参与排序（分值未知）"
          : "第 " + star.rank + " 位 / 共 " + target.stars.length + " 篇（分值已知 " + target.knownCount + " 篇）"
      })),
      fieldRow("发表年份", h("span", { text: describe(star.publicationYear) }))
    ];

    var contributions = star.scoreContributions;
    var keys = contributions && typeof contributions === "object" ? Object.keys(contributions) : [];
    rows.push(fieldRow("分项得分", h("span", {
      className: keys.length ? "mono" : "",
      text: keys.length
        ? keys.map(function (key) {
          return (SCORE_CONTRIBUTION_NAMES[key] || key) + " " + formatScore(numberOrNull(contributions[key]));
        }).join(" · ")
        : "未记录"
    })));

    return h("details", { className: "drawer-details" }, [
      h("summary", { text: "检索分值与分项" }),
      h("dl", { className: "field-list detail-fields" }, rows),
      h("p", { className: "note note-empty", text: "分值只决定核查优先级与图中半径，不作为引用性质、荣誉等级或筛选依据。" })
    ]);
  }

  function fulltextDetails(row) {
    if (!row) return null;
    var fulltext = row.fulltext || {};
    var reference = row.reference_match || {};
    var url = fulltext.final_url || fulltext.url;

    return h("details", { className: "drawer-details" }, [
      h("summary", { text: "全文与核查记录" }),
      h("dl", { className: "field-list detail-fields" }, [
        fieldRow("全文状态", statusBadge("fulltext", fulltext.status || null)),
        fieldRow("是否已读全文", h("span", { text: fulltextReadText(fulltext.status) })),
        fieldRow("全文版本", h("span", { text: describe(fulltext.version) })),
        fieldRow("解析工具", h("span", { text: describe(fulltext.parser) })),
        fieldRow("核查日期", h("span", { text: describe(fulltext.checked_at) })),
        fieldRow("全文地址", url ? linkNode(url, url) : h("span", { text: "未知" })),
        fieldRow("参考文献状态", statusBadge("reference", reference.status || null)),
        fieldRow("目标作品 ID", h("code", { text: describe(row.target_work_id) })),
        fieldRow("引用作品 ID", h("code", { text: describe(row.citing_work_id) }))
      ])
    ]);
  }

  function ledgerAction(star) {
    if (!star.ledgerRow) return null;
    return h("div", { className: "drawer-section" }, [
      h("a", {
        className: "action",
        text: "在证据账本中查看该论文对",
        attrs: { href: "#" + star.anchorId, "data-open": "evidence", "data-jump": star.anchorId }
      })
    ]);
  }

  function rawRecordSection(row) {
    if (!row) return null;
    return h("details", { className: "drawer-details raw-record" }, [
      h("summary", { text: "原始账本记录与字段说明" }),
      h("p", {
        className: "note note-empty",
        text: "证据编号 evidence_id、模块三 evidence_key、decision_trace、manual_corrections、verified_honors 与 reference_match.excerpt 均原样取自账本；模块三负责正文核查，模块四负责合并编号与覆盖统计，覆盖统计口径见 coverage.json，当前筛选不改变该口径。"
      }),
      h("pre", { text: JSON.stringify(row, null, 2) })
    ]);
  }

  function renderDrawer() {
    var star = starByKey(state.selectedKey);
    var body = document.getElementById("drawer-body");
    body.textContent = "";

    if (!star) {
      closeDrawer();
      return;
    }

    var row = findStarButton(star.key, "list");
    var rows = Array.from(row.parentElement.children);
    var position = rows.indexOf(row) + 1;
    document.getElementById("drawer-position").textContent =
      star.sourceLabel + "  ·  " + position + " / " + rows.length;
    var verdict = document.getElementById("drawer-verdict");
    verdict.replaceChildren();
    function addRole(labels, scope) {
      if (!labels.length) return;
      verdict.appendChild(h("span", { className: "verdict-role" }, [
        labels.map(label => LABEL_NAMES[label]).join(" · "), h("small", { text: scope })
      ]));
    }
    addRole(selectedLabels(star.confirmedLabels, "single"), "单独归因");
    addRole(selectedLabels(star.groupLabels, "group"), "共同归因");
    if (!verdict.childElementCount) verdict.textContent = star.ledgerRow ? "证据不足" : citationRole(star);
    if (star.ledgerRow) verdict.appendChild(h("small", { text: progressName(star.progress) }));
    verdict.className = "index-status-" + star.status;
    drawer.querySelector(".drawer-nav").hidden = rows.length === 1;
    document.getElementById("drawer-prev").disabled = !row.previousElementSibling;
    document.getElementById("drawer-next").disabled = !row.nextElementSibling;
    document.getElementById("drawer-title").textContent = star.citingTitle || star.citingId || "未命名引用论文";
    body.scrollTop = 0;
    drawer.querySelector(".drawer-inner").scrollTop = 0;

    var meta = document.getElementById("drawer-meta");
    meta.textContent = "";
    var year = yearText(star);
    if (year) meta.appendChild(h("span", { className: "num", text: year }));
    if (star.citingDoi) meta.appendChild(linkNode(star.citingDoi, "DOI ↗"));
    if (star.authors.length) meta.appendChild(byline(star.authors));
    if (!star.ledgerRow && star.citingId) meta.appendChild(h("code", { text: star.citingId }));
    var overlap = overlapLabels(star.ledgerRow);
    if (overlap?.length) meta.appendChild(h("span", { className: "overlap-yes", text: describe(overlap) + "参与撰写" }));
    if (star.mergedIds.length) {
      meta.append("合并版本（计为一篇）", ...star.mergedIds.map(id => linkNode("https://openalex.org/" + id, id)));
    }

    [
      evidenceSection(star),
      star.honors.length ? honorSection(star) : null,
      attributionSection(star.ledgerRow),
      screeningSection(star),
      scoreDetails(star),
      fulltextDetails(star.ledgerRow),
      rawRecordSection(star.ledgerRow),
      ledgerAction(star)
    ].forEach(function (node) {
      if (node) body.appendChild(node);
    });
  }

  function openDrawer() {
    if (drawer.open) return;
    if (window.matchMedia("(max-width: 1000px)").matches) drawer.showModal();
    else drawer.show();
  }

  function closeDrawer() {
    if (drawer.open) drawer.close();
  }

  /* 渲染：论文索引 */

  function allStarsPilot() {
    var target = currentTarget();
    return !!target && target.stars.length > 0 && target.stars.every(function (star) { return star.pilot; });
  }

  function indexRow(star) {
    var active = state.selectedKey === star.key;
    var meta = [];
    var year = yearText(star);
    if (year) meta.push(h("span", { className: "index-year", text: year }));
    var author = star.authors.find(name => name.toLowerCase().includes(state.filters.query));
    if (author) meta.push(h("span", { className: "index-author", text: author }));
    var statusText = citationRole(star);
    if (star.progress === "fulltext_unavailable") statusText = "未获全文";
    meta.push(h("span", { className: "index-status index-status-" + star.status }, [
      h("span", { className: "status-dot", attrs: { "aria-hidden": "true" } }),
      h("span", { text: statusText })
    ]));
    if (star.verifiedHonors.length) meta.push(h("span", { className: "index-honor", text: [...new Set(star.verifiedHonors.map(honorTitle))].join(" · ") }));
    if (star.status === "positive" && overlapLabels(star.ledgerRow)?.length) {
      meta.push(h("span", { className: "overlap-yes", text: "原作作者参与" }));
    }
    if (star.pilot && !allStarsPilot()) meta.push(h("span", { className: "index-pilot", text: "练习样例" }));

    return h("button", {
      className: "list-group-item list-group-item-action index-row" + (active ? " is-active" : ""),
      attrs: {
        type: "button",
        "data-star-key": star.key,
        "aria-pressed": active ? "true" : "false"
      }
    }, [
      star.rank === null ? null : h("span", {
        className: "index-rank",
        text: "#" + star.rank,
        title: "核查优先级次序（分值只决定优先级与半径）"
      }),
      h("span", { className: "index-main" }, [
        h("span", { className: "index-title", text: star.citingTitle || star.citingId || "未命名引用论文" }),
        h("span", { className: "index-meta" }, meta)
      ])
    ]);
  }

  function emptyTargetMessage(target) {
    return target.retrieval?.status === "query_failed"
      ? "本次引用检索失败，候选数量未知。"
      : "本次检索范围内没有引用候选。";
  }

  function renderList() {
    var list = document.getElementById("atlas-list");
    var count = document.getElementById("atlas-list-count");
    list.textContent = "";

    if (!state.data) {
      count.textContent = "";
      list.appendChild(h("p", { className: "index-empty", text: "尚未加载数据文件。" }));
      return;
    }

    var stars = visibleStars();

    var target = currentTarget();
    count.textContent = target?.retrieval?.status === "query_failed" ? "检索失败" : stars.length + " 篇";

    if (!stars.length) {
      var message = target && !target.stars.length ? emptyTargetMessage(target) : "没有符合当前筛选条件的论文。";
      list.appendChild(h("p", { className: "index-empty", text: message }));
      return;
    }

    stars.forEach(function (star) {
      list.appendChild(indexRow(star));
    });

    syncHighlight();
  }

  function syncListSelection() {
    var rows = document.querySelectorAll("#atlas-list [data-star-key]");
    Array.prototype.forEach.call(rows, function (row) {
      var active = row.getAttribute("data-star-key") === state.selectedKey;
      row.classList.toggle("is-active", active);
      row.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function renderFilterSummary() {
    document.getElementById("plot-reset").hidden = !isFiltered();
    document.getElementById("control-reset").hidden = !isFiltered() && document.getElementById("filter-panel").hidden;
    var activeCount = Object.keys(FACET_CONTAINERS).filter(key => state.filters[key] !== "all").length;
    var toggle = document.getElementById("filter-toggle");
    toggle.querySelector("span").textContent = activeCount ? "筛选 · " + activeCount : "筛选";
    toggle.setAttribute("aria-label", activeCount ? "已选 " + activeCount + " 项筛选" : "更多筛选");
    var countNode = document.getElementById("filter-summary-count");
    var detail = document.getElementById("filter-summary");
    var target = currentTarget();

    if (!state.data || !target || !target.stars.length) {
      countNode.textContent = "";
      detail.textContent = "";
      return;
    }

    var visible = visibleStars();
    countNode.textContent = "显示 " + visible.length + " / " + target.stars.length + (isFiltered() ? " · 已筛选" : "");
    detail.textContent = "显示 " + visible.length + " / " + target.stars.length + " 篇（尚无正文核查记录 " +
      visible.filter(star => !star.ledgerRow).length +
      " 篇，已确认引用性质 " + visible.filter(function (star) { return star.confirmedLabels.length; }).length +
      " 篇）。同一篇可同时包含单独与共同归因。";
  }

  /* 渲染：次级分区 */

  function setWarning(text, kind) {
    var warning = document.getElementById("data-warning");
    warning.textContent = text || "";
    warning.className = "data-warning" + (kind ? " data-warning-" + kind : "");
    warning.hidden = !text;
  }

  function renderSourceSummary() {
    var container = document.getElementById("source-summary");
    container.textContent = "";

    if (!state.data) {
      container.appendChild(fieldRow("数据文件", h("span", { text: "未加载" })));
      return;
    }

    var source = state.data.source || {};
    var ledger = state.data.ledger || [];
    var pilotCount = ledger.filter(isPilot).length;

    container.appendChild(fieldRow("后端输出目录", h("code", { text: source.data_dir || "未知" })));
    container.appendChild(fieldRow("账本文件", h("code", { text: source.ledger_file || "ledger.jsonl" })));
    container.appendChild(fieldRow("覆盖统计文件", h("code", { text: source.coverage_file || "coverage.json" })));
    container.appendChild(fieldRow("生态证据文件", h("code", { text: source.ecosystem_file || "未提供" })));
    container.appendChild(fieldRow("账本论文对", h("span", {
      text: ledger.length + " 对（其中练习样例 " + pilotCount + " 对）"
    })));
    container.appendChild(fieldRow("图谱候选", h("span", {
      text: state.stars.length + " 篇（含账本论文对 " + ledger.length + " 对）"
    })));
  }

  function ratioText(entry) {
    var count = entry && typeof entry.count === "number" ? entry.count : null;
    var denominator = entry && typeof entry.denominator === "number" ? entry.denominator : null;
    return {
      text: (count === null ? "未知" : String(count)) + " / " + (denominator === null ? "未知" : String(denominator)),
      count: count,
      denominator: denominator
    };
  }

  function coverageRow(def, entry) {
    var ratio = ratioText(entry);
    var bar = h("span", { className: "meter" });
    if (ratio.count !== null && ratio.denominator) {
      var width = Math.max(0, Math.min(100, (ratio.count / ratio.denominator) * 100));
      bar.appendChild(h("span", { className: "meter-fill", attrs: { style: "width:" + width + "%" } }));
    }
    var children = [
      h("div", { className: "stage-head" }, [
        h("span", { className: "stage-name", text: def.name }),
        h("span", { className: "stage-ratio", text: ratio.text })
      ]),
      bar,
      h("p", { className: "stage-note", text: "分母：" + def.denominator })
    ];
    if (entry && entry.source) {
      children.push(h("p", { className: "stage-note", text: "来源：" + entry.source }));
    }
    return h("li", { className: "stage" }, children);
  }

  function handoffRow(target, queue) {
    var summary = target.title + " · " + (queue.size ? "已回传 " + queue.returned + " / " + queue.size + " 篇" : "交接清单为空");
    var lines = [];
    var dataFile = requestedDataFile();
    for (var [key, label] of [["pending", "待回传"], ["outside", "队列外记录"]]) {
      if (!queue[key].length) continue;
      summary += " · " + label + " " + queue[key].length + " 篇";
      for (var id of queue[key]) {
        var star = target.stars.find(item => !item.pilot && item.citingId === id);
        var query = new URLSearchParams({ target: target.id, citing: id, source: "formal" });
        if (dataFile) query.set("data", dataFile);
        var link = star ? h("a", { text: (star.citingTitle || id) + " ↗", attrs: { href: "?" + query } }) : id;
        lines.push(h("p", {}, [label + " · ", link]));
      }
    }
    if (!lines.length) return h("p", { className: "panel-note", text: summary });
    return h("details", { className: "source-details handoff" }, [h("summary", { text: summary }), ...lines]);
  }

  function renderCoverage() {
    var body = document.getElementById("coverage-body");
    body.textContent = "";

    if (!state.data) {
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var coverage = state.data.coverage || {};
    var run = coverage.dsh;
    var handoffs = coverage.handoff_by_work;
    if (run || Object.keys(handoffs || {}).length) {
      body.appendChild(h("h3", { className: "sub-title", text: "全文交接" }));
      state.targets.forEach(target => {
        var queue = handoffs?.[target.id];
        if (queue) {
          body.appendChild(handoffRow(target, queue));
        } else if (target.retrieval) {
          var status = target.retrieval.status === "query_failed" ? "引用检索失败" : "未提供交接清单";
          body.appendChild(h("p", { className: "panel-note", text: target.title + " · " + status }));
        }
      });
    }
    if (coverage.selection) {
      body.appendChild(h("h3", { className: "sub-title", text: "代表作筛选" }));
      body.appendChild(h("p", { text: coverage.selection.summary }));
    }
    if (coverage.pilot_retrieval) {
      const pilot = coverage.pilot_retrieval;
      body.appendChild(h("p", {
        className: "note note-pilot",
        text: "练习检索 · " + pilot.source + " · 命中 " + pilot.matched_count + " 条，去重后 " +
          pilot.unique_count + " 篇。以下正式统计已排除练习数据。"
      }));
    }
    if (run) {
      body.appendChild(h("h3", { className: "sub-title", text: run.scholar + " · 检索范围" }));
      body.appendChild(h("dl", { className: "meta-list" }, [
        fieldRow("DSH 运行", h("code", { text: run.run_id })),
        fieldRow("检索状态", h("span", { text: run.retrieval_status })),
        fieldRow("调研重点", h("span", { text: describeOr(run.research_focus, "未提供") })),
        fieldRow("发表年份", h("span", { text: (run.from_year || "不限") + " 至 " + (run.to_year || "不限") })),
        fieldRow("文献类型", h("span", { text: run.work_types.join("、") || "不限" })),
        fieldRow("初检候选池上限", h("span", { text: String(run.pool_limit) })),
        ...(run.discovery_limit ? [fieldRow("扩检上限", h("span", { text: String(run.discovery_limit) }))] : []),
        fieldRow("常规优先上限", h("span", { text: String(run.citation_limit) }))
      ]));
    }
    var provenance = coverage.provenance;
    if (provenance) {
      var sources = h("details", { className: "source-details" }, [h("summary", { text: "输入来源与统计范围" })]);
      sources.appendChild(h("dl", { className: "meta-list" }, [
        fieldRow("证据输入", h("code", { text: describeOr(provenance.evidence_input, "未提供") })),
        fieldRow("检索输入", h("code", { text: describeOr(provenance.retrieval_input, "未提供") })),
        fieldRow("代表作输入", h("code", { text: describeOr(provenance.selected_works_input, "未提供") })),
        fieldRow("正式过滤规则", h("code", { text: describeOr(provenance.formal_filter, "未提供") })),
        fieldRow("正式论文对", h("span", { text: describe(provenance.formal_pair_count) })),
        fieldRow("排除的练习样例记录", h("span", { text: describe(coverage.pilot_records_excluded) })),
        fieldRow("代表作 ID", h("span", { text: describe(provenance.representative_work_ids) })),
        fieldRow("全文检查日期", h("span", { text: describe(provenance.fulltext_checked_at) }))
      ]));
      body.appendChild(sources);
    }

    var stages = h("ol", { className: "stage-list" });
    COVERAGE_STAGES.forEach(function (def) {
      if (def.key === "supported_pairs" && !coverage.supported_pairs) return;
      if (def.key === "preflight_deferred" && coverage.preflight_deferred?.denominator == null) return;
      if (def.key === "entered_review_queue" && coverage.explicit_queue_size === null) {
        def = { key: def.key, name: "已收到的正式记录", denominator: "未提供全文交接清单" };
      }
      stages.appendChild(coverageRow(def, coverage[def.key]));
    });
    body.appendChild(h("h3", { className: "sub-title", text: "分阶段论文对计数" }));
    body.appendChild(stages);
    if (coverage.pdf_excerpt_matches) {
      body.appendChild(h("p", { className: "panel-note",
        text: "PDF 指定页匹配 " + ratioText(coverage.pdf_excerpt_matches).text + " 条，分母为全部非空正文短引。"
      }));
    }

    body.appendChild(h("h3", { className: "sub-title", text: "已确认引用性质（按论文对计一次）" }));
    var labels = coverage.confirmed_labels || {};
    var labelList = h("ul", { className: "stage-list stage-list-labels" });
    Object.keys(LABEL_NAMES).forEach(function (label) {
      labelList.appendChild(coverageRow(
        { name: LABEL_NAMES[label], denominator: "正文已定位的论文对" },
        labels[label]
      ));
    });
    body.appendChild(labelList);
    body.appendChild(h("p", {
      className: "panel-note panel-note-tight",
      text: "覆盖统计只计正式论文对。同一论文对的多处证据在每个性质下计一次。"
    }));
  }

  function visibleLedgerStars() {
    var ledger = (state.data && state.data.ledger) || [];
    var byMergeKey = {};
    state.stars.forEach(function (star) { byMergeKey[star.mergeKey] = star; });

    var out = [];
    var seen = {};
    ledger.forEach(function (row) {
      var mergeKey = mergeKeyOf(row);
      if (seen[mergeKey]) return;
      var star = byMergeKey[mergeKey];
      if (star && starMatches(star, null)) {
        seen[mergeKey] = true;
        out.push(star);
      }
    });
    return out;
  }

  function renderEvidence() {
    var body = document.getElementById("evidence-body");
    var count = document.getElementById("evidence-count");
    body.textContent = "";

    if (!state.data) {
      count.textContent = "";
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var stars = visibleLedgerStars();
    var ledger = state.data.ledger || [];
    count.textContent = stars.length + " / " + ledger.length + " 对";

    if (!stars.length) {
      body.appendChild(h("p", { className: "empty", text: ledger.length
        ? "没有符合当前筛选条件的账本论文对。" : "尚未接收正文核查记录。" }));
      return;
    }

    var list = h("div", { className: "pair-list" });
    stars.forEach(function (star) {
      list.appendChild(pairNode(star.ledgerRow, star.anchorId));
    });
    body.appendChild(list);
  }

  function ecosystemNode(record) {
    var sourceUrl = record.source_url || record.evidence_url || record.resource_url;
    var id = record.ecosystem_evidence_id;
    var metrics = { stars: "星标", forks: "派生仓库", downloads: "下载量" };
    var reach = Object.keys(metrics).filter(key => record[key] != null)
      .map(key => metrics[key] + " " + record[key]);
    var extraKeys = Object.keys(record).filter(function (key) {
      return !ECOSYSTEM_KNOWN_FIELDS[key];
    });

    var children = [
      h("h4", { className: "eco-title", text: record.external_user_or_project }),
      h("p", { className: "eco-meta", text: (record.pilot_preview ? "试跑资料 · 不计入正式统计 · " : "") +
        record.resource_type + " · " + record.checked_at }),
      h("p", { className: "allowed-conclusion", text: record.allowed_conclusion }),
      record.related_evidence_id && document.getElementById("report-link")
        ? h("a", { attrs: { href: "../report.html#" + record.related_evidence_id },
          text: "关联引文 " + record.related_evidence_id + " ↗" }) : null,
      h("details", { className: "source-details" }, [
        h("summary", { text: "查看原文与关联依据" }),
        h("blockquote", { className: "excerpt", text: record.evidence_excerpt }),
        h("p", { text: record.connection_basis }),
        h("div", { className: "eco-links" }, [
          record.target_url ? linkNode(record.target_url, "代表作记录 ↗") : null,
          sourceUrl !== record.resource_url ? linkNode(record.resource_url, "项目主页 ↗") : null,
          linkNode(sourceUrl, "证据来源 ↗"),
          record.author_url ? linkNode(record.author_url, "作者主页 ↗") : null,
          record.implementation_url ? linkNode(record.implementation_url, "策略实现 ↗") : null,
          record.configuration_url ? linkNode(record.configuration_url, "训练配置 ↗") : null
        ])
      ]),
      reach.length ? h("p", { className: "propagation-note", text: "传播指标（仅供参考） · " + reach.join(" · ") }) : null,
      document.getElementById("report-link")
        ? h("a", { className: "evidence-id", text: id + " ↗", attrs: { href: "../report.html#" + id } })
        : h("code", { className: "evidence-id", text: id })
    ];

    if (extraKeys.length) {
      children.push(h("details", { className: "source-details" }, [
        h("summary", { text: "其他来源字段" }),
        h("dl", { className: "field-list field-list-plain" }, extraKeys.map(function (key) {
          return fieldRow(key, h("span", { text: describe(record[key]) }));
        }))
      ]));
    }

    return h("article", { className: "eco", attrs: {
      id: id, tabindex: "-1", "data-work": normalizeWorkId(record.target_work_id)
    } }, children);
  }

  function renderEcosystem() {
    var body = document.getElementById("ecosystem-body");
    var count = document.getElementById("ecosystem-count");
    body.textContent = "";

    if (!state.data) {
      count.textContent = "";
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var allRecords = state.data.ecosystem || [];
    var records = allRecords.filter(record => !record.exclusion_reason || record.pilot_preview);
    var excluded = allRecords.filter(record => record.exclusion_reason && !record.pilot_preview);
    var previews = records.filter(record => record.pilot_preview).length;
    var impact = (state.data.coverage && state.data.coverage.ecosystem_impact) || {};
    count.textContent = "正式 " + (records.length - previews) + " 条" + (previews ? " · 试跑 " + previews + " 条" : "") +
      (excluded.length ? " · 未纳入 " + excluded.length + " 条" : "");
    if (excluded.length) {
      body.appendChild(h("details", { className: "source-details" }, [
        h("summary", { text: "查看未纳入原因" }),
        ...excluded.map(record => h("p", { text: [
          record.ecosystem_evidence_id, record.external_user_or_project, record.exclusion_reason
        ].filter(Boolean).join(" · ") }))
      ]));
    }

    if (!records.length) {
      body.appendChild(h("p", { className: "empty", text: impact.input_provided
        ? "本次没有可纳入的外部影响证据。" : "尚未提供外部影响证据。" }));
      return;
    }

    var groups = {};
    records.forEach(function (record) {
      var key = normalizeWorkId(record.target_work_id) || "未注明代表作";
      if (!groups[key]) groups[key] = [];
      groups[key].push(record);
    });

    Object.keys(groups).sort().forEach(function (key) {
      var rows = groups[key];
      var title = state.targets.find(target => target.id === key)?.title || rows.find(row => row.target_title)?.target_title;
      body.appendChild(h("h3", { className: "sub-title", text: title ? title + "（" + key + "）" : key }));
      var list = h("div", { className: "eco-list" });
      rows.forEach(function (record) {
        list.appendChild(ecosystemNode(record));
      });
      body.appendChild(list);
    });
  }

  function renderAll() {
    renderSourceSummary();
    renderTargetSelect();
    renderFacets();
    renderHeader();
    renderPlot();
    renderList();
    renderFilterSummary();
    renderEvidence();
    renderCoverage();
    renderEcosystem();
    renderDrawer();
  }

  /* 交互 */

  function findStarButton(key, scope) {
    if (!key) return null;
    var selector = scope === "list"
      ? '#atlas-list [data-star-key="' + key + '"]'
      : '#atlas-stars [data-star-key="' + key + '"]';
    return document.querySelector(selector);
  }

  function focusNode(node) {
    if (!node) return;
    try {
      node.focus({ preventScroll: true });
    } catch (error) {
      node.focus();
    }
  }

  function pruneSelection() {
    var star = starByKey(state.selectedKey);
    if (star && !starMatches(star, null)) state.selectedKey = null;
  }

  function selectStar(key, scope) {
    state.selectedKey = key;
    state.lastTrigger = { key: key, scope: scope };
    state.hoverKey = null;
    state.hoverScope = null;
    renderPlot();
    syncListSelection();
    renderDrawer();
    openDrawer();
  }

  function toggleFacet(facet, value) {
    state.plotPage = 0;
    if (state.filters[facet] === value && Object.hasOwn(GAP_NAMES, value)) value = "gaps";
    state.filters[facet] = facet !== "outcome" && state.filters[facet] === value ? "all" : value;
    pruneSelection();
    renderFacets();
    renderPlot();
    renderList();
    renderFilterSummary();
    renderEvidence();
    renderDrawer();

    var container = document.getElementById(FACET_CONTAINERS[facet]);
    if (!container) return;
    var chips = container.querySelectorAll("[data-value]");
    var active = state.filters[facet] === value ? value : null;
    for (var index = 0; index < chips.length; index += 1) {
      if (chips[index].getAttribute("data-value") === active) {
        focusNode(chips[index]);
        return;
      }
    }
    if (chips.length) focusNode(chips[0]);
  }

  function clearFacetFilters() {
    state.filters.outcome = currentTarget()?.defaultOutcome || "all";
    Object.keys(FACET_CONTAINERS).forEach(function (key) { state.filters[key] = "all"; });
  }

  function applyFilters() {
    state.plotPage = 0;
    var target = document.getElementById("control-target");
    if (target && target.value !== state.filters.target) {
      state.filters.target = target.value;
      clearFacetFilters();
      document.getElementById("control-search").value = "";
      state.selectedKey = null;
      renderHeader();
    }
    state.filters.query = (document.getElementById("control-search").value || "").trim().toLowerCase();
    var checked = document.querySelector('input[name="atlas-source"]:checked');
    state.filters.source = checked ? checked.value : "all";

    pruneSelection();
    renderFacets();
    renderPlot();
    renderList();
    renderFilterSummary();
    renderEvidence();
    renderDrawer();
  }

  function resetFilters() {
    clearFacetFilters();
    state.filters.source = "all";
    state.filters.query = "";
    document.getElementById("control-search").value = "";
    var all = document.querySelector('input[name="atlas-source"][value="all"]');
    if (all) all.checked = true;
    applyFilters();
  }

  function openSection(id) {
    var node = document.getElementById(id);
    if (node && node.tagName === "DETAILS") node.open = true;
    return node;
  }

  function jumpTo(anchorId) {
    var target = document.getElementById(anchorId);
    if (!target) return;
    target.scrollIntoView({ block: "start" });
    try {
      window.history.replaceState(null, "", "#" + anchorId);
    } catch (error) {
      window.location.hash = anchorId;
    }
    if (typeof target.focus === "function") {
      try {
        target.focus({ preventScroll: true });
      } catch (error) {
        target.focus();
      }
    }
  }

  function bindDisclosure(buttonId, panelId) {
    var button = document.getElementById(buttonId);
    var panel = document.getElementById(panelId);
    if (!button || !panel) return;
    button.addEventListener("click", function () {
      var open = panel.hidden;
      panel.hidden = !open;
      button.setAttribute("aria-expanded", open ? "true" : "false");
      if (panelId === "filter-panel") renderFilterSummary();
      if (!open) return;
      if (panelId === "filter-panel") {
        var first = panel.querySelector("select, input, button");
        if (first) focusNode(first);
      }
      if (panelId === "legend-panel") positionLabels();
    });
  }

  function setPane(pane) {
    state.pane = pane;
    var workspace = document.getElementById("workspace");
    workspace.setAttribute("data-pane", pane);

    var tabs = document.querySelectorAll(".ws-tab");
    Array.prototype.forEach.call(tabs, function (tab) {
      var active = tab.getAttribute("data-pane") === pane;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
      tab.tabIndex = active ? 0 : -1;
    });

    if (pane === "graph") positionLabels();
  }

  /* 数据加载 */

  function requestedDataFile() {
    var requested = new URLSearchParams(window.location.search).get("data");
    if (!requested) return null;
    if (/^[A-Za-z][A-Za-z0-9+.-]*:/.test(requested) || requested.indexOf("//") === 0 || requested.indexOf("..") !== -1) {
      return null;
    }
    return requested;
  }

  function showLoadFailure(path) {
    setWarning("未能加载数据文件 " + path +
      "。请先运行 python dashboard/build_dashboard_data.py --data-dir <后端输出目录> 生成数据文件。", "error");
  }

  function adoptData(path) {
    state.data = window[DATA_GLOBAL] || null;
    if (!state.data) return false;

    state.stars = buildStars(state.data);
    state.targets = buildTargets(state.stars, state.data.coverage?.dsh);
    var requested = new URLSearchParams(window.location.search).get("target");
    state.filters.target = state.targets.find(target => target.id === requested)?.id || state.targets[0]?.id || null;
    clearFacetFilters();
    state.filters.source = "all";
    state.filters.query = "";
    state.selectedKey = null;
    return true;
  }

  function loadData() {
    var path = requestedDataFile() || DEFAULT_DATA_FILE;
    var script = document.createElement("script");
    script.src = path;
    script.onload = function () {
      if (!adoptData(path)) {
        state.data = null;
        renderAll();
        showLoadFailure(path);
        return;
      }
      var query = new URLSearchParams(window.location.search);
      var evidence = query.get("evidence");
      var star = evidence && state.stars.find(item => item.occurrences.some(o => o.evidence_id === evidence));
      if (!evidence && query.has("citing")) {
        star = state.stars.find(item => item.targetId === query.get("target") &&
          item.citingId === query.get("citing") && item.sourceKind === query.get("source"));
      }
      if (star) {
        state.filters.target = star.targetId;
        state.filters.outcome = star.ledgerRow ? (star.confirmedLabels.length ? "supported" : "gaps") : "all";
      }
      renderAll();
      var eco = evidence && document.getElementById(evidence);
      if (eco && eco.classList.contains("eco")) {
        openSection("ecosystem");
        eco.querySelector("details").open = true;
        jumpTo(evidence);
        return;
      }
      if (star || location.hash === "#analysis" || query.has("target")) {
        document.getElementById("analysis").scrollIntoView();
      }
      if (star) {
        selectStar(star.key, "stars");
        if (!evidence) return;
        var index = star.occurrences.findIndex(item => item.evidence_id === evidence);
        var passage = drawer.querySelectorAll(".occurrence")[index];
        passage.classList.add("linked-passage");
        passage.scrollIntoView({ block: "nearest" });
      } else if (evidence || query.has("citing")) {
        setWarning("当前数据中找不到" + (evidence ? "证据 " + evidence : "论文 " + query.get("citing")) + "，请检查报告版本。", "error");
      }
    };
    script.onerror = function () {
      state.data = null;
      renderAll();
      showLoadFailure(path);
    };
    document.body.appendChild(script);
  }

  /* 事件 */

  document.getElementById("plot-pages").addEventListener("click", function (event) {
    var button = event.target.closest("button");
    if (!button) return;
    state.plotPage += button.id === "plot-next" ? 1 : -1;
    state.selectedKey = null;
    state.lastTrigger = null;
    closeDrawer();
    renderPlot();
    var first = document.querySelector("#atlas-stars [data-star-key]");
    var row = findStarButton(first.dataset.starKey, "list");
    if (row) row.scrollIntoView({ block: "nearest" });
  });

  document.getElementById("overview").addEventListener("click", function (event) {
    var row = event.target.closest("[data-outcome]");
    if (!row) return;
    state.selectedKey = null;
    setPane("graph");
    clearFacetFilters();
    state.filters.outcome = row.dataset.outcome;
    document.getElementById("control-search").value = "";
    document.getElementById("source-" + row.dataset.source).checked = true;
    applyFilters();
  });

  var navLinks = Array.from(document.querySelectorAll('.appnav-link[href^="#"]'));
  function markSection() {
    var current = navLinks.findLast(link => document.querySelector(link.hash).getBoundingClientRect().top <= 130);
    // 在大屏上，最后一个展开的分区可能无法滚到导航条下方。
    if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1) {
      var panel = document.getElementById(location.hash.slice(1))?.closest(".panel[open]");
      if (panel) current = navLinks.find(link => link.hash === "#" + panel.id);
    }
    if (current?.hasAttribute("aria-current")) return;
    navLinks.forEach(link => {
      if (link === current) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  }
  window.addEventListener("scroll", markSection, { passive: true });

  drawer.addEventListener("close", function () {
    var trigger = state.lastTrigger;
    state.selectedKey = null;
    state.lastTrigger = null;
    renderPlot();
    syncListSelection();
    if (trigger) focusNode(findStarButton(trigger.key, trigger.scope));
  });

  drawer.addEventListener("click", function (event) {
    if (event.target === drawer) drawer.close();
  });

  document.getElementById("drawer-close").addEventListener("click", function () {
    closeDrawer();
  });

  function stepPaper(direction) {
    var row = findStarButton(state.selectedKey, "list");
    var next = direction === 1 ? row.nextElementSibling : row.previousElementSibling;
    if (next) selectStar(next.dataset.starKey, state.lastTrigger.scope);
  }

  document.getElementById("drawer-prev").addEventListener("click", () => stepPaper(-1));
  document.getElementById("drawer-next").addEventListener("click", () => stepPaper(1));

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.closest) return;

    var starTrigger = target.closest("[data-star-key]");
    if (starTrigger) {
      if (starTrigger.closest("#atlas-stars, #atlas-labels")) {
        selectStar(starTrigger.getAttribute("data-star-key"), "stars");
        return;
      }
      if (starTrigger.closest("#atlas-list")) {
        selectStar(starTrigger.getAttribute("data-star-key"), "list");
        return;
      }
    }

    if (drawer.open && !target.closest("#paper-drawer")) {
      state.lastTrigger = null;
      closeDrawer();
    }

    var facetTrigger = target.closest("[data-facet]");
    if (facetTrigger) {
      toggleFacet(facetTrigger.getAttribute("data-facet"), facetTrigger.getAttribute("data-value"));
      return;
    }

    var openTrigger = target.closest("[data-open]");
    if (openTrigger) {
      if (openTrigger.id === "summary-ecosystem") document.getElementById("work-summary").close();
      var sectionId = openTrigger.getAttribute("data-open");
      var jumpId = openTrigger.getAttribute("data-jump");
      var insideDrawer = !!openTrigger.closest("#paper-drawer");
      var section = openSection(sectionId);
      event.preventDefault();
      if (insideDrawer) {
        state.lastTrigger = null;
        closeDrawer();
      }
      if (jumpId && document.getElementById(jumpId)) {
        jumpTo(jumpId);
      } else if (section) {
        jumpTo(sectionId);
      }
      markSection();
      return;
    }

    var jumpTrigger = target.closest("[data-jump]");
    if (jumpTrigger) {
      var anchorId = jumpTrigger.getAttribute("data-jump");
      if (!document.getElementById(anchorId)) return;
      event.preventDefault();
      jumpTo(anchorId);
    }
  });

  function hoverTrigger(event) {
    if (!event.target || !event.target.closest) return null;
    return event.target.closest("[data-star-key]");
  }

  function hoverScopeOf(trigger) {
    if (trigger.closest("#atlas-stars, #atlas-labels")) return "stars";
    if (trigger.closest("#atlas-list")) return "list";
    return null;
  }

  function onPointerEnter(event) {
    var trigger = hoverTrigger(event);
    if (!trigger) return;
    var scope = hoverScopeOf(trigger);
    if (!scope) return;
    setHover(trigger.getAttribute("data-star-key"), scope);
  }

  function onPointerLeave(event) {
    var trigger = hoverTrigger(event);
    if (!trigger) return;
    var next = event.relatedTarget && event.relatedTarget.closest
      ? event.relatedTarget.closest("[data-star-key]")
      : null;
    if (next === trigger) return;
    setHover(null, null);
  }

  document.addEventListener("mouseover", onPointerEnter);
  document.addEventListener("mouseout", onPointerLeave);
  document.addEventListener("focusin", onPointerEnter);
  document.addEventListener("focusout", onPointerLeave);

  document.getElementById("control-target").addEventListener("change", applyFilters);
  document.getElementById("overview-target").addEventListener("change", function () {
    document.getElementById("control-target").value = this.value;
    applyFilters();
  });
  document.getElementById("control-outcome").addEventListener("change", function () {
    state.filters.outcome = this.value;
    applyFilters();
  });
  document.getElementById("control-search").addEventListener("input", applyFilters);
  document.getElementById("control-source").addEventListener("change", applyFilters);
  document.getElementById("control-reset").addEventListener("click", resetFilters);
  document.getElementById("plot-reset").addEventListener("click", resetFilters);

  var present = document.getElementById("present");
  present.hidden = !document.fullscreenEnabled;
  present.addEventListener("click", function () {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen();
  });
  document.addEventListener("fullscreenchange", function () {
    present.querySelector("span").textContent = document.fullscreenElement ? "退出全屏" : "全屏演示";
  });

  bindDisclosure("legend-toggle", "legend-panel");
  bindDisclosure("filter-toggle", "filter-panel");

  Array.prototype.forEach.call(document.querySelectorAll(".ws-tab"), function (tab) {
    tab.addEventListener("click", function () {
      setPane(tab.getAttribute("data-pane"));
    });
    tab.addEventListener("keydown", function (event) {
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      event.preventDefault();
      var next = event.key === "ArrowRight"
        ? tab.nextElementSibling || tab.parentNode.firstElementChild
        : tab.previousElementSibling || tab.parentNode.lastElementChild;
      if (!next || !next.classList.contains("ws-tab")) return;
      setPane(next.getAttribute("data-pane"));
      focusNode(next);
    });
  });

  document.addEventListener("keydown", function (event) {
    if (!drawer.open || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "Escape" || event.key === "Esc") closeDrawer();
    if (event.key === "ArrowLeft") stepPaper(-1);
    if (event.key === "ArrowRight") stepPaper(1);
  });

  window.addEventListener("resize", function () {
    positionLabels();
    var star = state.hoverScope === "stars" ? starByKey(state.hoverKey) : null;
    if (star) positionTip(star);
  });

  if (window.matchMedia) {
    var narrowQuery = window.matchMedia(NARROW_QUERY);
    var onNarrowChange = function () {
      if (state.data) renderPlot();
    };
    if (narrowQuery.addEventListener) narrowQuery.addEventListener("change", onNarrowChange);
    else if (narrowQuery.addListener) narrowQuery.addListener(onNarrowChange);
  }

  setPane("graph");
  loadData();
})();
