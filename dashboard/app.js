(function () {
  "use strict";

  var DATA_GLOBAL = "MODULE4_DASHBOARD_DATA";
  var DEFAULT_DATA_FILE = "data/dashboard-data.js";

  var R_INNER = 0.32;
  var R_OUTER = 0.85;
  var R_UNKNOWN = 0.95;
  var GOLDEN_ANGLE = 2.399963229728653;
  var ANGLE_OFFSET = 0.62;
  var SVG_NS = "http://www.w3.org/2000/svg";
  var LABEL_COUNT = 4;
  var LABEL_COUNT_NARROW = 1;
  var NARROW_QUERY = "(max-width: 720px)";

  var LABEL_NAMES = {
    method_adoption: "方法采用",
    resource_reuse: "资源复用",
    extension: "扩展",
    positive_evaluation: "正面评价",
    background_mention: "背景提及",
    limitation_criticism: "局限讨论"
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
    matched: "参考文献已匹配",
    found: "参考文献已找到",
    unmatched: "参考文献未匹配",
    unavailable: "参考文献不可用"
  };
  var ATTRIBUTION_NAMES = {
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
    confirmed: "已确认引用性质",
    unconfirmed: "已核查 · 性质未确认",
    ambiguous: "成组归因歧义",
    pending: "候选待核"
  };
  var STAR_STATUS_SHORT = {
    confirmed: "已确认",
    unconfirmed: "已核查",
    ambiguous: "归因歧义",
    pending: "待核"
  };
  var SCORE_CONTRIBUTION_NAMES = {
    relevance: "相关性",
    fulltext: "全文线索",
    prestige: "作者声望"
  };
  var PRIORITY_BANDS = [
    { value: "top10", name: "排名 1–10", test: function (star) { return star.rank !== null && star.rank <= 10; } },
    { value: "11-20", name: "排名 11–20", test: function (star) { return star.rank !== null && star.rank > 10 && star.rank <= 20; } },
    { value: "21+", name: "排名 21 及以后", test: function (star) { return star.rank !== null && star.rank > 20; } },
    { value: "unknown", name: "分值未知", test: function (star) { return star.rank === null; } }
  ];

  var COVERAGE_STAGES = [
    { key: "retrieval_candidates", name: "检索候选", denominator: "候选池论文对总数" },
    { key: "entered_review_queue", name: "进入核查队列", denominator: "全文交接队列中的论文对" },
    { key: "fulltext_attempted", name: "尝试获取全文", denominator: "进入核查队列的论文对" },
    { key: "fulltext_readable", name: "全文可读", denominator: "尝试获取全文的论文对" },
    { key: "reference_matched", name: "参考文献匹配", denominator: "全文可读的论文对" },
    { key: "body_context_located", name: "正文引用定位", denominator: "参考文献匹配的论文对" },
    { key: "grouped_attribution_ambiguous", name: "成组归因歧义", denominator: "正文已定位的论文对" },
    { key: "usage_unknown", name: "用途未知", denominator: "进入核查队列的论文对" }
  ];

  var ECOSYSTEM_KNOWN_FIELDS = {
    target_work_id: true,
    target_title: true,
    resource_type: true,
    resource_url: true,
    external_user_or_project: true,
    connection_basis: true,
    evidence_excerpt: true,
    checked_at: true,
    allowed_conclusion: true,
    source_url: true,
    evidence_url: true,
    ecosystem_evidence_id: true
  };
  var HONOR_KNOWN_FIELDS = {
    name: true,
    honor: true,
    source_url: true,
    award_year: true
  };

  var state = {
    data: null,
    stars: [],
    targets: [],
    filters: { target: null, verify: "all", honor: "all", band: "all", source: "all", query: "" },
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
    var url = text.match(/^(?:https?:\/\/)?(?:www\.)?openalex\.org\/(W\d+)\/?$/i);
    if (url) return url[1].toUpperCase();
    var bare = text.match(/^(W\d+)$/i);
    if (bare) return bare[1].toUpperCase();
    return text;
  }

  function mergeKeyOf(targetId, citingId) {
    return normalizeWorkId(targetId) + "\u0000" + normalizeWorkId(citingId);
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

  function isAmbiguousOccurrence(row, occurrence) {
    var status = occurrence.attribution_status;
    if (status) return AMBIGUOUS_STATUSES[status] === true;
    return isAmbiguousRow(row);
  }

  function confirmedLabels(row) {
    var labels = [];
    (row.occurrences || []).forEach(function (occurrence) {
      if (isAmbiguousOccurrence(row, occurrence)) return;
      (occurrence.labels || []).forEach(function (label) {
        if (labels.indexOf(label) === -1) labels.push(label);
      });
    });
    return labels;
  }

  function isStarAmbiguous(row) {
    if (isAmbiguousRow(row)) return true;
    var occurrences = row.occurrences || [];
    if (!occurrences.length) return false;
    return occurrences.every(function (occurrence) {
      return isAmbiguousOccurrence(row, occurrence);
    });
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

  function stripRail(occurrence) {
    return h("div", { className: "occurrence-head strip-rail" }, [
      h("code", { className: "evidence-id", text: occurrence.evidence_id || "无编号" }),
      railItem("occurrence-marker", "标记", describe(occurrence.marker)),
      railItem("occurrence-locator", "位置", locatorText(occurrence.locator)),
      statusBadge("attribution", occurrence.attribution_status || null)
    ]);
  }

  function citationStrip(row, occurrence) {
    var ambiguous = isAmbiguousOccurrence(row, occurrence);

    var body = [h("blockquote", { className: "excerpt", text: occurrence.excerpt || "尚无可引用原文" })];

    if (ambiguous) {
      body.push(h("p", {
        className: "occurrence-ambiguous",
        text: "成组歧义，未确认目标论文贡献；不据此记方法采用或正面评价。"
      }));
    } else if ((occurrence.labels || []).length) {
      body.push(h("p", { className: "occurrence-labels" }, [h("span", { className: "row-label", text: "引用性质：" })].concat(
        occurrence.labels.map(labelChip)
      )));
    } else {
      body.push(h("p", { className: "occurrence-labels occurrence-labels-none", text: "引用性质：用途未确认" }));
    }

    if (occurrence.reason) {
      body.push(h("p", { className: "reason", text: "判断理由：" + occurrence.reason }));
    }
    if (occurrence.evidence_key) {
      body.push(h("p", { className: "evidence-key", text: "模块三 evidence_key：" + occurrence.evidence_key }));
    }
    if (occurrence.source_url) {
      body.push(h("p", { className: "occurrence-source" }, [
        h("span", { className: "row-label", text: "原文来源：" }),
        linkNode(occurrence.source_url, occurrence.source_url)
      ]));
    }

    return h("li", {
      className: "occurrence strip" + (ambiguous ? " occurrence-ambiguous" : "")
    }, [stripRail(occurrence), h("div", { className: "strip-body" }, body)]);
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
      statusBadge("reference", reference.status || null)
    ];

    return h("header", { className: "pair-head" }, [
      pairWorks(row),
      h("div", { className: "badge-row" }, badges)
    ]);
  }

  function pairFieldRows(row) {
    var fulltext = row.fulltext || {};
    var reference = row.reference_match || {};

    return [
      fieldRow("目标作品 ID", h("code", { text: describe(row.target_work_id) })),
      fieldRow("引用作品 ID", h("code", { text: describe(row.citing_work_id) })),
      fieldRow("引用论文 DOI", row.citing_doi ? linkNode(row.citing_doi, row.citing_doi) : h("span", { text: "未知" })),
      fieldRow("引用论文作者", h("span", { text: describe(row.citing_authors) })),
      fieldRow("与目标学者重合", h("span", {
        className: (row.author_overlap || []).length ? "overlap overlap-yes" : "overlap",
        text: describe(row.author_overlap)
      })),
      fieldRow("全文状态", statusBadge("fulltext", fulltext.status || null)),
      fieldRow("全文版本", h("span", { text: describe(fulltext.version) })),
      fieldRow("解析工具", h("span", { text: describe(fulltext.parser) })),
      fieldRow("核查日期", h("span", { text: describe(fulltext.checked_at) })),
      fieldRow("全文地址", (fulltext.final_url || fulltext.url)
        ? linkNode(fulltext.final_url || fulltext.url, fulltext.final_url || fulltext.url)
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
    if (isPilot(row)) {
      notes.push(h("p", { className: "note note-pilot", text: "试跑练习记录，不计入正式覆盖统计，也不作为课程结论。" }));
    }
    if (isAmbiguousRow(row)) {
      notes.push(h("p", { className: "note note-ambiguous", text: "成组引文无法将贡献单独归到目标代表作，不据此确认正面评价或方法采用。" }));
    }
    if ((row.author_overlap || []).length) {
      notes.push(h("p", { className: "note note-overlap", text: "该引用论文与目标学者存在作者重合。共同署名只说明身份与参与，不能代替正文依据；是否属于独立外部引用需结合正文证据判断。" }));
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
      children.push(h("p", { className: "note note-empty", text: "无正文片段：全文不可得或引用未定位，模块四不生成证据片段。" }));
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
      return {
        name: item.name || "",
        honor: item.honor || "",
        award_year: item.award_year === undefined ? null : item.award_year,
        source_url: sourceUrl,
        verified: isSafeUrl(sourceUrl),
        extra: Object.keys(item).filter(function (key) {
          return !HONOR_KNOWN_FIELDS[key];
        }),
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
      citing_doi: raw.citing_doi || "",
      publication_year: raw.publication_year === undefined ? null : raw.publication_year,
      priority_score: numberOrNull(raw.priority_score),
      score_contributions: raw.score_contributions || null,
      honors: normalizeHonors(raw.honors),
      source_kind: raw.source_kind || null
    };
  }

  function mergeCandidate(star, candidate) {
    if (!star.targetTitle && candidate.target_title) star.targetTitle = candidate.target_title;
    if (!star.citingTitle && candidate.citing_title) star.citingTitle = candidate.citing_title;
    if (!star.citingDoi && candidate.citing_doi) star.citingDoi = candidate.citing_doi;
    if (star.publicationYear === null && candidate.publication_year !== null && candidate.publication_year !== undefined) {
      star.publicationYear = candidate.publication_year;
    }
    if (star.priorityScore === null && candidate.priority_score !== null) star.priorityScore = candidate.priority_score;
    if (!star.scoreContributions && candidate.score_contributions) star.scoreContributions = candidate.score_contributions;
    if (candidate.honors.length) star.honors = candidate.honors;
    if (candidate.source_kind === "pilot") star.sourceKind = "pilot";
    else if (!star.sourceKind && candidate.source_kind) star.sourceKind = candidate.source_kind;
  }

  function decorateStar(star) {
    var row = star.ledgerRow;
    star.confirmedLabels = row ? confirmedLabels(row) : [];
    star.contextStatusKey = row ? (contextStatus(row) || "missing") : null;
    star.ambiguous = row ? isStarAmbiguous(row) : false;
    star.occurrences = row ? (row.occurrences || []) : [];
    star.status = !row
      ? "pending"
      : star.confirmedLabels.length ? "confirmed" : star.ambiguous ? "ambiguous" : "unconfirmed";
    star.verifiedHonors = star.honors.filter(function (honor) { return honor.verified; });
    star.scoreKnown = typeof star.priorityScore === "number" && isFinite(star.priorityScore);
    star.pilot = star.sourceKind !== "formal";
    star.sourceLabel = star.sourceKind === "formal"
      ? "正式检索"
      : star.sourceKind === "pilot" ? "练习样例" : "来源未标注 · 按练习样例处理";
    star.searchText = (star.citingTitle + " " + star.citingId).toLowerCase();
  }

  function buildStars(data) {
    var ledger = Array.isArray(data.ledger) ? data.ledger : [];
    var byMergeKey = {};
    var stars = [];

    ledger.forEach(function (row) {
      var mergeKey = mergeKeyOf(row.target_work_id, row.citing_work_id);
      if (byMergeKey[mergeKey]) return;
      var star = {
        mergeKey: mergeKey,
        targetId: normalizeWorkId(row.target_work_id),
        targetTitle: row.target_title || "",
        citingId: normalizeWorkId(row.citing_work_id),
        citingTitle: row.citing_title || "",
        citingDoi: row.citing_doi || "",
        publicationYear: null,
        priorityScore: null,
        scoreContributions: null,
        honors: [],
        sourceKind: isPilot(row) ? "pilot" : "formal",
        ledgerRow: row
      };
      byMergeKey[mergeKey] = star;
      stars.push(star);
    });

    (Array.isArray(data.graph_candidates) ? data.graph_candidates : []).forEach(function (raw) {
      var candidate = normalizeCandidate(raw);
      if (!candidate) return;
      var mergeKey = mergeKeyOf(candidate.target_work_id, candidate.citing_work_id);
      var star = byMergeKey[mergeKey];
      if (!star) {
        star = {
          mergeKey: mergeKey,
          targetId: normalizeWorkId(candidate.target_work_id),
          targetTitle: "",
          citingId: normalizeWorkId(candidate.citing_work_id),
          citingTitle: "",
          citingDoi: "",
          publicationYear: null,
          priorityScore: null,
          scoreContributions: null,
          honors: [],
          sourceKind: null,
          ledgerRow: null
        };
        byMergeKey[mergeKey] = star;
        stars.push(star);
      }
      mergeCandidate(star, candidate);
    });

    var usedKeys = {};
    stars.forEach(function (star) {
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

  function buildTargets(stars) {
    var map = {};
    var list = [];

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

    list.forEach(layoutTarget);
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

  function placeStar(radius, angle, placed) {
    if (!placed.length) return polar(radius, angle);
    var best = null;
    var bestClearance = -1;
    for (var sample = 0; sample < 96; sample += 1) {
      var spot = polar(radius, angle + sample * (Math.PI * 2 / 96));
      var clearance = Infinity;
      for (var index = 0; index < placed.length; index += 1) {
        var dx = placed[index].x - spot.x;
        var dy = placed[index].y - spot.y;
        clearance = Math.min(clearance, dx * dx + dy * dy);
      }
      if (clearance > bestClearance) {
        bestClearance = clearance;
        best = spot;
      }
    }
    return best;
  }

  function layoutTarget(target) {
    var stars = target.stars;
    var known = stars.filter(function (star) { return star.scoreKnown; });
    var max = null;
    var min = null;

    known.forEach(function (star) {
      if (max === null || star.priorityScore > max) max = star.priorityScore;
      if (min === null || star.priorityScore < min) min = star.priorityScore;
    });

    stars.forEach(function (star) {
      star.rank = star.scoreKnown
        ? 1 + known.filter(function (other) { return other.priorityScore > star.priorityScore; }).length
        : null;
    });

    var ordered = stars.slice().sort(function (a, b) {
      if (a.scoreKnown !== b.scoreKnown) return a.scoreKnown ? -1 : 1;
      if (a.scoreKnown && a.priorityScore !== b.priorityScore) return b.priorityScore - a.priorityScore;
      return a.citingId < b.citingId ? -1 : a.citingId > b.citingId ? 1 : 0;
    });

    var placed = [];
    ordered.forEach(function (star, index) {
      var radius;
      if (!star.scoreKnown) {
        radius = R_UNKNOWN;
      } else if (max === min) {
        radius = R_INNER;
      } else {
        radius = R_INNER + (1 - (star.priorityScore - min) / (max - min)) * (R_OUTER - R_INNER);
      }
      var spot = placeStar(radius, index * GOLDEN_ANGLE + ANGLE_OFFSET, placed);
      placed.push(spot);
      star.geometry = spot;
    });

    target.scoreMax = max;
    target.scoreMin = min;
    target.knownCount = known.length;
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

  function verifyMatches(star, value) {
    if (value.indexOf("label:") === 0) return star.confirmedLabels.indexOf(value.slice(6)) !== -1;
    if (value === "no_confirmed") return !!star.ledgerRow && star.confirmedLabels.length === 0;
    if (value === "pending") return !star.ledgerRow;
    if (value.indexOf("status:") === 0) return star.contextStatusKey === value.slice(7);
    return false;
  }

  function honorTitle(honor) {
    return honor.honor || "未注明荣誉名称";
  }

  function honorMatches(star, value) {
    if (value === "none") return star.verifiedHonors.length === 0;
    if (value.indexOf("honor:") !== 0) return false;
    var title = value.slice(6);
    return star.verifiedHonors.some(function (honor) {
      return honorTitle(honor) === title;
    });
  }

  function bandMatches(star, value) {
    for (var index = 0; index < PRIORITY_BANDS.length; index += 1) {
      if (PRIORITY_BANDS[index].value === value) return PRIORITY_BANDS[index].test(star);
    }
    return false;
  }

  function facetValueMatches(star, facet, value) {
    if (facet === "verify") return verifyMatches(star, value);
    if (facet === "honor") return honorMatches(star, value);
    if (facet === "band") return bandMatches(star, value);
    return false;
  }

  function starMatches(star, skipFacet) {
    var filters = state.filters;
    if (filters.target !== null && star.targetId !== filters.target) return false;
    if (skipFacet !== "verify" && filters.verify !== "all" && !verifyMatches(star, filters.verify)) return false;
    if (skipFacet !== "honor" && filters.honor !== "all" && !honorMatches(star, filters.honor)) return false;
    if (skipFacet !== "band" && filters.band !== "all" && !bandMatches(star, filters.band)) return false;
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
    return filters.verify !== "all" || filters.honor !== "all" || filters.band !== "all" ||
      filters.source !== "all" || !!filters.query;
  }

  function verifyOptions(target) {
    var seen = {};
    target.stars.forEach(function (star) {
      star.confirmedLabels.forEach(function (label) { seen["label:" + label] = true; });
      if (star.ledgerRow && !star.confirmedLabels.length) seen.no_confirmed = true;
      if (!star.ledgerRow) seen.pending = true;
      if (star.contextStatusKey) seen["status:" + star.contextStatusKey] = true;
    });

    var options = [];
    Object.keys(LABEL_NAMES).forEach(function (label) {
      if (seen["label:" + label]) options.push({ value: "label:" + label, name: LABEL_NAMES[label] });
    });
    Object.keys(seen).forEach(function (key) {
      if (key.indexOf("label:") !== 0) return;
      var label = key.slice(6);
      if (Object.prototype.hasOwnProperty.call(LABEL_NAMES, label)) return;
      options.push({ value: key, name: label + "（未登记标签）" });
    });
    if (seen.no_confirmed) options.push({ value: "no_confirmed", name: "无已确认性质" });
    if (seen.pending) options.push({ value: "pending", name: "候选待核" });
    Object.keys(seen).filter(function (key) { return key.indexOf("status:") === 0; }).sort().forEach(function (key) {
      var status = key.slice(7);
      options.push({
        value: key,
        name: status === "missing"
          ? "核查状态未知"
          : Object.prototype.hasOwnProperty.call(CONTEXT_NAMES, status) ? CONTEXT_NAMES[status] : status + "（未登记取值）"
      });
    });
    return options;
  }

  function honorOptions(target) {
    var seen = {};
    target.stars.forEach(function (star) {
      star.verifiedHonors.forEach(function (honor) { seen[honorTitle(honor)] = true; });
    });

    var options = Object.keys(seen).sort().map(function (title) {
      return { value: "honor:" + title, name: title };
    });
    if (target.stars.some(function (star) { return !star.verifiedHonors.length; })) {
      options.push({ value: "none", name: "无已核验荣誉" });
    }
    return options;
  }

  function bandOptions(target) {
    return PRIORITY_BANDS.filter(function (band) {
      return target.stars.some(band.test);
    }).map(function (band) {
      return { value: band.value, name: band.name };
    });
  }

  /* 渲染：页头与筛选控件 */

  function optionNode(value, text) {
    return h("option", { text: text, attrs: { value: value } });
  }

  function fillSelect(select, options) {
    select.textContent = "";
    options.forEach(function (option) {
      select.appendChild(optionNode(option.value, option.text));
    });
  }

  function renderTargetSelect() {
    var select = document.getElementById("control-target");
    var options = state.targets.map(function (target) {
      return {
        value: target.id,
        text: target.title + (target.id ? "（" + target.id + "）" : "") + " · " + target.stars.length + " 篇"
      };
    });
    fillSelect(select, options);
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
    renderFacet("facet-verify-chips", "verify", target ? verifyOptions(target) : []);
    renderFacet("facet-honor-chips", "honor", target ? honorOptions(target) : []);
    renderFacet("facet-priority-chips", "band", target ? bandOptions(target) : []);
  }

  function renderHeader() {
    var titleNode = document.getElementById("target-title");
    var countsNode = document.getElementById("target-counts");
    var tagNode = document.getElementById("source-tag");
    var target = currentTarget();

    titleNode.textContent = target ? target.title : "";
    countsNode.textContent = "";

    if (!target) {
      tagNode.hidden = true;
      tagNode.textContent = "";
      return;
    }

    var total = target.stars.length;
    var checked = target.stars.filter(function (star) { return !!star.ledgerRow; }).length;
    countsNode.textContent = total + " 篇候选引用 · " + checked + " 条核查记录 · " + (total - checked) + " 篇待核";

    var pilotCount = target.stars.filter(function (star) { return star.pilot; }).length;
    tagNode.hidden = false;
    if (!pilotCount) {
      tagNode.className = "tag tag-formal";
      tagNode.textContent = "正式检索";
    } else {
      tagNode.className = "tag tag-pilot";
      tagNode.textContent = pilotCount === total
        ? "练习样例 · 不计入正式统计"
        : "含练习样例 " + pilotCount + " / " + total + " · 不计入正式统计";
    }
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
    core.setAttribute("aria-label", "目标代表作：" + target.title);
  }

  /* 渲染：图谱 */

  function renderGuides(hasUnknown) {
    var svg = document.getElementById("atlas-guides");
    svg.textContent = "";

    var defs = [
      { radius: R_INNER, className: "guide" },
      { radius: R_OUTER, className: "guide guide-major" }
    ];
    if (hasUnknown) defs.push({ radius: R_UNKNOWN, className: "guide guide-unknown" });

    defs.forEach(function (def) {
      var circle = document.createElementNS(SVG_NS, "circle");
      circle.setAttribute("cx", "50");
      circle.setAttribute("cy", "50");
      circle.setAttribute("r", (def.radius * 50).toFixed(2));
      circle.setAttribute("class", def.className);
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
      star.scoreKnown ? "优先级排名 " + star.rank + "，分值 " + formatScore(star.priorityScore) : "优先级分值未知",
      star.sourceLabel
    ];
    if (star.verifiedHonors.length) parts.push("含已核验荣誉 " + star.verifiedHonors.length + " 项");
    return parts.join("；");
  }

  function starNode(star) {
    var classes = ["node", "node-" + star.status];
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

    if (star.verifiedHonors.length) {
      node.appendChild(h("span", { className: "node-ring", attrs: { "aria-hidden": "true" } }));
    }
    return node;
  }

  function labelCount() {
    if (window.matchMedia && window.matchMedia(NARROW_QUERY).matches) return LABEL_COUNT_NARROW;
    return LABEL_COUNT;
  }

  function labelCandidates(visible) {
    return visible
      .filter(function (star) { return star.rank !== null && briefTitle(star.citingTitle); })
      .sort(function (a, b) { return a.rank - b.rank; })
      .slice(0, labelCount());
  }

  function renderLabels(visible) {
    var container = document.getElementById("atlas-labels");
    container.textContent = "";

    labelCandidates(visible).forEach(function (star) {
      container.appendChild(h("span", {
        className: "node-label",
        text: briefTitle(star.citingTitle),
        attrs: { "data-star-key": star.key }
      }));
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

  function placeLabelRect(size, star, width, height, placed, core) {
    var pad = 6;
    var gap = Math.max(11, size * 0.024);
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

    var best = null;
    var bestPenalty = Infinity;

    candidates.forEach(function (candidate, index) {
      var x = clamp(candidate[0], pad, size - width - pad);
      var y = clamp(candidate[1], pad, size - height - pad);
      var penalty = index;
      if (core && overlaps(x, y, width, height, core.x, core.y, core.w, core.h)) penalty += 100;
      placed.forEach(function (rect) {
        if (overlaps(x, y, width, height, rect.x, rect.y, rect.w, rect.h)) penalty += 50;
      });
      if (penalty < bestPenalty) {
        bestPenalty = penalty;
        best = { x: x, y: y, w: width, h: height };
      }
    });

    return best;
  }

  function positionLabels() {
    var field = document.getElementById("atlas-field");
    var container = document.getElementById("atlas-labels");
    if (!field || !container) return;

    var size = field.clientWidth;
    if (!size) return;

    var core = coreRect();
    var placed = [];
    var labels = container.querySelectorAll(".node-label");

    Array.prototype.forEach.call(labels, function (label) {
      var star = starByKey(label.getAttribute("data-star-key"));
      if (!star || !star.geometry) return;
      var width = label.offsetWidth;
      var height = label.offsetHeight;
      if (!width || !height) return;
      var spot = placeLabelRect(size, star, width, height, placed, core);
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
    empty.hidden = true;
    state.hoverKey = null;
    state.hoverScope = null;
    hideTip();

    var target = currentTarget();
    var visible = target ? visibleStars() : [];
    var hasUnknown = visible.some(function (star) { return !star.scoreKnown; });

    renderCore();
    renderGuides(hasUnknown);
    renderSpokes(visible);

    var mixed = !!target &&
      target.stars.some(function (star) { return star.pilot; }) &&
      target.stars.some(function (star) { return !star.pilot; });
    container.setAttribute("data-pilot-mixed", mixed ? "true" : "false");

    if (!state.data) {
      showCanvasEmpty("尚未加载数据文件。");
    } else if (!target) {
      showCanvasEmpty("数据中没有可展示的论文对。");
    } else if (!visible.length) {
      showCanvasEmpty("当前筛选没有匹配的论文。可在“筛选”中重置筛选，恢复全部 " + target.stars.length + " 篇。");
    } else {
      visible.forEach(function (star) {
        container.appendChild(starNode(star));
      });
      renderLabels(visible);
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
    toggleClass(document.querySelectorAll("#atlas-stars [data-star-key]"), "is-hover", hover);
    toggleClass(document.querySelectorAll("#atlas-spokes [data-star-key]"), "is-hover", hover);
    toggleClass(document.querySelectorAll("#atlas-list [data-star-key]"), "is-hover", hover);

    var field = document.getElementById("atlas-field");
    if (field) field.setAttribute("data-hover", hover ? "true" : "false");
  }

  function tipMeta(star) {
    var parts = [];
    var year = yearText(star);
    if (year) parts.push(year);
    parts.push(star.rank === null ? "分值未知" : "排名 #" + star.rank);
    parts.push(STAR_STATUS_NAMES[star.status]);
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
    if (star && scope === "stars") showTip(star);
    else hideTip();
  }

  /* 渲染：论文抽屉 */

  function honorNode(honor) {
    var children = [
      h("p", { className: "honor-title", text: honorTitle(honor) }),
      h("p", { className: "honor-meta" }, [
        h("span", { text: honor.name || "未注明获奖人" }),
        h("span", { text: " · " }),
        h("span", { text: honor.award_year === null || honor.award_year === undefined ? "年份未知" : String(honor.award_year) + " 年" })
      ])
    ];

    if (honor.verified) {
      children.push(h("p", { className: "honor-source" }, [
        h("span", { className: "row-label", text: "来源：" }),
        linkNode(honor.source_url, honor.source_url)
      ]));
    } else {
      children.push(h("p", { className: "honor-source honor-unverified", text: "来源未提供，不作为已核验荣誉显示。" }));
    }

    if (honor.extra.length) {
      children.push(h("p", { className: "honor-extra", text: "其他字段：" + honor.extra.map(function (key) {
        return key + "：" + describe(honor.raw[key]);
      }).join("；") }));
    }

    return h("li", { className: "honor" + (honor.verified ? "" : " honor-unverified-item") }, children);
  }

  function fulltextReadText(status) {
    if (status === null || status === undefined || status === "") return "未记录全文状态";
    return FULLTEXT_READ_TEXT[status] || "未读取正文：" + status;
  }

  function drawerBadges(star) {
    var row = star.ledgerRow;
    var badges = [];
    var seen = {};

    function add(badge) {
      var text = badge.textContent;
      if (seen[text]) return;
      seen[text] = true;
      badges.push(badge);
    }

    add(h("span", {
      className: "badge " + (star.pilot ? "badge-pilot" : "badge-formal"),
      text: star.sourceLabel
    }));
    add(h("span", {
      className: "badge badge-" + (star.status === "confirmed" ? "ok" : star.status === "pending" ? "muted" : "warn"),
      text: STAR_STATUS_NAMES[star.status]
    }));
    if (row) {
      add(statusBadge("context", contextStatus(row)));
      add(statusBadge("fulltext", (row.fulltext || {}).status || null));
      add(statusBadge("reference", (row.reference_match || {}).status || null));
    }
    return h("div", { className: "badge-row" }, badges);
  }

  function evidenceSection(star) {
    var children = [h("h3", { className: "drawer-subtitle", text: "正文证据" })];

    if (!star.ledgerRow) {
      children.push(h("p", { className: "note note-empty", text: "候选待核：账本中没有该论文对，模块四未生成证据片段。" }));
    } else if (!star.occurrences.length) {
      children.push(h("p", { className: "note note-empty", text: "无正文片段：全文不可得或引用未定位，模块四不生成证据片段。" }));
    } else {
      children.push(h("ol", { className: "occurrence-list" }, star.occurrences.map(function (occurrence) {
        return citationStrip(star.ledgerRow, occurrence);
      })));
    }

    return h("section", { className: "drawer-section" }, children);
  }

  function attributionSection(row) {
    if (!row) return null;
    var reference = row.reference_match || {};
    var overlap = row.author_overlap;
    var hasOverlap = Array.isArray(overlap);

    return h("section", { className: "drawer-section" }, [
      h("h3", { className: "drawer-subtitle", text: "归因与参考文献" }),
      h("dl", { className: "field-list detail-fields" }, [
        fieldRow("与目标学者重合", h("span", {
          className: hasOverlap && overlap.length ? "overlap overlap-yes" : "overlap",
          text: !hasOverlap ? "未记录" : overlap.length ? describe(overlap) : "无重合"
        })),
        fieldRow("参考文献标记", h("span", { className: "mono", text: describe(reference.marker || reference.citation_marker) })),
        fieldRow("参考文献位置", h("span", { className: "mono", text: locatorText(reference.locator || reference.page) })),
        fieldRow("引用论文作者", h("span", { text: describe(row.citing_authors) }))
      ])
    ]);
  }

  function honorSection(star) {
    return h("section", { className: "drawer-section" }, [
      h("h3", { className: "drawer-subtitle", text: "荣誉" }),
      star.honors.length
        ? h("ul", { className: "honor-list" }, star.honors.map(honorNode))
        : h("p", { className: "note note-empty", text: "无荣誉记录。" })
    ]);
  }

  function scoreDetails(star) {
    var target = currentTarget();
    var rows = [
      fieldRow("检索分值", h("span", { className: "detail-score", text: star.scoreKnown ? formatScore(star.priorityScore) : "未知" })),
      fieldRow("本代表作内排名", h("span", {
        text: star.rank === null || !target
          ? "不参与排名（分值未知）"
          : "第 " + star.rank + " 名 / 共 " + target.stars.length + " 篇（分值已知 " + target.knownCount + " 篇）"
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
      h("dl", { className: "field-list detail-fields" }, rows)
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

  function renderDrawer() {
    var star = starByKey(state.selectedKey);
    var body = document.getElementById("drawer-body");
    body.textContent = "";

    if (!star) {
      closeDrawer();
      return;
    }

    document.getElementById("drawer-title").textContent = star.citingTitle || star.citingId || "未命名引用论文";

    var meta = document.getElementById("drawer-meta");
    meta.textContent = "";
    meta.appendChild(h("code", { text: star.citingId || "无引用作品 ID" }));
    var year = yearText(star);
    if (year) meta.appendChild(h("span", { className: "num", text: year }));
    if (star.citingDoi) meta.appendChild(linkNode(star.citingDoi, star.citingDoi));

    [
      drawerBadges(star),
      evidenceSection(star),
      attributionSection(star.ledgerRow),
      honorSection(star),
      scoreDetails(star),
      fulltextDetails(star.ledgerRow),
      ledgerAction(star)
    ].forEach(function (node) {
      if (node) body.appendChild(node);
    });
  }

  function openDrawer() {
    if (drawer.open) return;
    if (typeof drawer.showModal === "function") drawer.showModal();
    else drawer.setAttribute("open", "");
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
    meta.push(h("span", { className: "index-status index-status-" + star.status }, [
      h("span", { className: "status-dot", attrs: { "aria-hidden": "true" } }),
      h("span", { text: STAR_STATUS_SHORT[star.status] })
    ]));
    if (star.verifiedHonors.length) meta.push(h("span", { className: "index-honor", text: "荣誉 " + star.verifiedHonors.length }));
    if (star.pilot && !allStarsPilot()) meta.push(h("span", { className: "index-pilot", text: "练习样例" }));

    return h("button", {
      className: "list-group-item list-group-item-action index-row" + (active ? " is-active" : ""),
      attrs: {
        type: "button",
        "data-star-key": star.key,
        "aria-pressed": active ? "true" : "false"
      }
    }, [
      h("span", { className: "index-rank", text: star.rank === null ? "—" : "#" + star.rank }),
      h("span", { className: "index-main" }, [
        h("span", { className: "index-title", text: star.citingTitle || star.citingId || "未命名引用论文" }),
        h("span", { className: "index-meta" }, meta)
      ])
    ]);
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

    var stars = visibleStars().slice().sort(function (a, b) {
      if (a.rank === null && b.rank === null) return a.citingId < b.citingId ? -1 : 1;
      if (a.rank === null) return 1;
      if (b.rank === null) return -1;
      if (a.rank !== b.rank) return a.rank - b.rank;
      return a.citingId < b.citingId ? -1 : 1;
    });

    count.textContent = stars.length + " 篇";

    if (!stars.length) {
      list.appendChild(h("p", { className: "index-empty", text: "没有符合当前筛选条件的论文。" }));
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
    var countNode = document.getElementById("filter-summary-count");
    var detail = document.getElementById("filter-summary");
    var target = currentTarget();

    if (!state.data || !target) {
      countNode.textContent = "";
      detail.textContent = "";
      return;
    }

    var visible = visibleStars();
    countNode.textContent = "显示 " + visible.length + " / " + target.stars.length + (isFiltered() ? " · 已筛选" : "");
    detail.textContent = "显示 " + visible.length + " / " + target.stars.length + " 篇（待核候选 " +
      visible.filter(function (star) { return star.status === "pending"; }).length +
      " 篇）。当前视图计数，不改变 coverage.json 的统计口径。";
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

  function renderCoverage() {
    var body = document.getElementById("coverage-body");
    body.textContent = "";

    if (!state.data) {
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var coverage = state.data.coverage || {};
    body.appendChild(h("dl", { className: "meta-list" }, [
      fieldRow("统计范围", h("code", { text: describe(coverage.scope) })),
      fieldRow("计数单位", h("span", { text: describe(coverage.counting_unit) })),
      fieldRow("排除的练习样例记录", h("span", { text: describe(coverage.pilot_records_excluded) }))
    ]));

    var provenance = coverage.provenance;
    if (provenance) {
      body.appendChild(h("h3", { className: "sub-title", text: "输入来源" }));
      body.appendChild(h("dl", { className: "meta-list" }, [
        fieldRow("证据输入", h("code", { text: describeOr(provenance.evidence_input, "未提供") })),
        fieldRow("检索输入", h("code", { text: describeOr(provenance.retrieval_input, "未提供") })),
        fieldRow("代表作输入", h("code", { text: describeOr(provenance.selected_works_input, "未提供") })),
        fieldRow("正式过滤规则", h("code", { text: describeOr(provenance.formal_filter, "未提供") })),
        fieldRow("正式论文对", h("span", { text: describe(provenance.formal_pair_count) })),
        fieldRow("代表作 ID", h("span", { text: describe(provenance.representative_work_ids) })),
        fieldRow("全文检查日期", h("span", { text: describe(provenance.fulltext_checked_at) }))
      ]));
    }

    var stages = h("ol", { className: "stage-list" });
    COVERAGE_STAGES.forEach(function (def) {
      stages.appendChild(coverageRow(def, coverage[def.key]));
    });
    body.appendChild(h("h3", { className: "sub-title", text: "分阶段论文对计数" }));
    body.appendChild(stages);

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
      text: "成组归因歧义的论文对不计入任何已确认引用性质。"
    }));
  }

  function visibleLedgerStars() {
    var ledger = (state.data && state.data.ledger) || [];
    var byMergeKey = {};
    state.stars.forEach(function (star) { byMergeKey[star.mergeKey] = star; });

    var out = [];
    var seen = {};
    ledger.forEach(function (row) {
      var mergeKey = mergeKeyOf(row.target_work_id, row.citing_work_id);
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
      body.appendChild(h("p", { className: "empty", text: "没有符合当前筛选条件的账本论文对。" }));
      return;
    }

    var list = h("div", { className: "pair-list" });
    stars.forEach(function (star) {
      list.appendChild(pairNode(star.ledgerRow, star.anchorId));
    });
    body.appendChild(list);
  }

  function ecosystemNode(record) {
    var sourceUrl = record.source_url || record.evidence_url;
    var extraKeys = Object.keys(record).filter(function (key) {
      return !ECOSYSTEM_KNOWN_FIELDS[key];
    });

    var children = [
      h("h4", {
        className: "eco-title",
        text: describe(record.resource_type) + " · " + describe(record.external_user_or_project)
      }),
      h("dl", { className: "field-list" }, [
        fieldRow("生态证据编号", h("code", { text: describe(record.ecosystem_evidence_id) })),
        fieldRow("目标作品 ID", h("code", { text: describe(record.target_work_id) })),
        fieldRow("资源地址", record.resource_url ? linkNode(record.resource_url, record.resource_url) : h("span", { text: "未提供" })),
        fieldRow("关联依据", h("span", { text: describe(record.connection_basis) })),
        fieldRow("检查日期", h("span", { text: describe(record.checked_at) })),
        fieldRow("允许表述", h("span", { className: "allowed-conclusion", text: describe(record.allowed_conclusion) })),
        fieldRow("证据来源", sourceUrl ? linkNode(sourceUrl, sourceUrl) : h("span", { text: "未提供" }))
      ]),
      h("blockquote", { className: "excerpt", text: describe(record.evidence_excerpt) })
    ];

    if (extraKeys.length) {
      children.push(h("div", { className: "propagation" }, [
        h("p", { className: "propagation-note", text: "传播指标与其他来源字段（单独列示，不作为实际采用证据）：" }),
        h("dl", { className: "field-list field-list-plain" }, extraKeys.map(function (key) {
          return fieldRow(key, h("span", { text: describe(record[key]) }));
        }))
      ]));
    }

    return h("article", { className: "eco" }, children);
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

    var records = state.data.ecosystem || [];
    var impact = (state.data.coverage && state.data.coverage.ecosystem_impact) || {};
    count.textContent = records.length + " 条";

    body.appendChild(h("p", {
      className: "panel-note panel-note-tight",
      text: "生态记录 " + describe(impact.record_count) + " 条，涉及代表作 " + describe(impact.representative_work_count) +
        " 篇；是否提供生态输入：" + (impact.input_provided ? "是" : "否") + "。"
    }));

    if (!records.length) {
      body.appendChild(h("p", { className: "empty", text: "没有生态影响记录。未提供输入时不显示生态案例。" }));
      return;
    }

    var groups = {};
    records.forEach(function (record) {
      var key = String(record.target_work_id || "未注明代表作");
      if (!groups[key]) groups[key] = [];
      groups[key].push(record);
    });

    Object.keys(groups).sort().forEach(function (key) {
      var rows = groups[key];
      var title = rows[0].target_title || key;
      body.appendChild(h("h3", { className: "sub-title", text: title + "（" + key + "）" }));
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
    state.filters[facet] = state.filters[facet] === value ? "all" : value;
    pruneSelection();
    renderFacets();
    renderPlot();
    renderList();
    renderFilterSummary();
    renderEvidence();
    renderDrawer();

    var container = document.getElementById(facet === "verify"
      ? "facet-verify-chips"
      : facet === "honor" ? "facet-honor-chips" : "facet-priority-chips");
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

  function applyFilters() {
    var target = document.getElementById("control-target");
    if (target && target.value !== state.filters.target) {
      state.filters.target = target.value;
      state.filters.verify = "all";
      state.filters.honor = "all";
      state.filters.band = "all";
      state.selectedKey = null;
    }
    state.filters.query = (document.getElementById("control-search").value || "").trim().toLowerCase();
    var checked = document.querySelector('input[name="atlas-source"]:checked');
    state.filters.source = checked ? checked.value : "all";

    pruneSelection();
    renderFacets();
    renderHeader();
    renderPlot();
    renderList();
    renderFilterSummary();
    renderEvidence();
    renderDrawer();
  }

  function resetFilters() {
    state.filters.verify = "all";
    state.filters.honor = "all";
    state.filters.band = "all";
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
    state.targets = buildTargets(state.stars);
    state.filters.target = state.targets.length ? state.targets[0].id : null;
    state.filters.verify = "all";
    state.filters.honor = "all";
    state.filters.band = "all";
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
      renderAll();
    };
    script.onerror = function () {
      state.data = null;
      renderAll();
      showLoadFailure(path);
    };
    document.body.appendChild(script);
  }

  /* 事件 */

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

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || !target.closest) return;

    var starTrigger = target.closest("[data-star-key]");
    if (starTrigger) {
      if (starTrigger.closest("#atlas-stars")) {
        selectStar(starTrigger.getAttribute("data-star-key"), "stars");
        return;
      }
      if (starTrigger.closest("#atlas-list")) {
        selectStar(starTrigger.getAttribute("data-star-key"), "list");
        return;
      }
    }

    var facetTrigger = target.closest("[data-facet]");
    if (facetTrigger) {
      toggleFacet(facetTrigger.getAttribute("data-facet"), facetTrigger.getAttribute("data-value"));
      return;
    }

    var openTrigger = target.closest("[data-open]");
    if (openTrigger) {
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
    if (trigger.closest("#atlas-stars")) return "stars";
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
  document.getElementById("control-search").addEventListener("input", applyFilters);
  document.getElementById("control-source").addEventListener("change", applyFilters);
  document.getElementById("control-reset").addEventListener("click", resetFilters);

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
    if (event.key !== "Escape" && event.key !== "Esc") return;
    closeDrawer();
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
