(function () {
  "use strict";

  var DATA_GLOBAL = "MODULE4_DASHBOARD_DATA";
  var DEFAULT_DATA_FILE = "data/dashboard-data.js";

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

  var state = {
    data: null,
    filters: { target: "all", label: "all", context: "all", source: "all" }
  };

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

  function pairKey(row) {
    return String(row.target_work_id || "") + "\u0000" + String(row.citing_work_id || "");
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

  function locatorText(value) {
    if (value === null || value === undefined || value === "") return "未知";
    if (typeof value === "string") return value;
    return describe(value);
  }

  function fieldRow(term, valueNode) {
    return h("div", { className: "field-row" }, [
      h("dt", { text: term }),
      h("dd", {}, [valueNode])
    ]);
  }

  function hasExcerpt(occurrence) {
    return typeof occurrence.excerpt === "string" && occurrence.excerpt.trim() !== "";
  }

  function displayableOccurrence(row) {
    var occurrences = row.occurrences || [];
    for (var index = 0; index < occurrences.length; index += 1) {
      if (hasExcerpt(occurrences[index])) return occurrences[index];
    }
    return null;
  }

  function pairAnchorId(index) {
    return "pair-" + (index + 1);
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

  function heroStrip(row, occurrence) {
    var body = [h("blockquote", { className: "excerpt", text: occurrence.excerpt || "尚无可引用原文" })];
    var labels = occurrence.labels || [];

    if (!isAmbiguousOccurrence(row, occurrence)) {
      if (labels.length) {
        body.push(h("p", { className: "occurrence-labels" }, [h("span", { className: "row-label", text: "引用性质：" })].concat(
          labels.map(labelChip)
        )));
      } else {
        body.push(h("p", { className: "occurrence-labels occurrence-labels-none", text: "引用性质：用途未确认" }));
      }
    }

    return h("li", { className: "occurrence strip strip-hero" }, [
      stripRail(occurrence),
      h("div", { className: "strip-body" }, body)
    ]);
  }

  function heroDetailBody(row, occurrence) {
    var rows = [];
    if (occurrence.reason) {
      rows.push(fieldRow("判断理由", h("span", { text: occurrence.reason })));
    }
    if (occurrence.evidence_key) {
      rows.push(fieldRow("模块三 evidence_key", h("code", { text: occurrence.evidence_key })));
    }
    if (occurrence.source_url) {
      rows.push(fieldRow("原文来源", linkNode(occurrence.source_url, occurrence.source_url)));
    }

    var children = [h("dl", { className: "field-list field-list-plain" }, rows.concat(pairFieldRows(row)))];
    var notes = pairNotes(row);
    if (notes.length) children.push(h("div", { className: "note-group" }, notes));

    return h("div", { className: "spotlight-detail-body" }, children);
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

  function pairHead(row, options) {
    var fulltext = row.fulltext || {};
    var reference = row.reference_match || {};
    var pilot = isPilot(row);

    var badges = [
      h("span", {
        className: "badge " + (pilot ? "badge-pilot" : "badge-formal"),
        text: pilot ? "练习样例" : "正式记录"
      }),
      statusBadge("context", contextStatus(row)),
      statusBadge("fulltext", fulltext.status || null),
      statusBadge("reference", reference.status || null)
    ];

    if (options && options.ambiguityWarning && isAmbiguousRow(row)) {
      badges.push(h("span", {
        className: "badge badge-warn",
        text: "成组歧义 · 不据此确认方法采用或正面评价"
      }));
    }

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

  function setWarning(text, kind) {
    var warning = document.getElementById("data-warning");
    warning.textContent = text || "";
    warning.className = "data-warning" + (kind ? " data-warning-" + kind : "");
    warning.hidden = !text;
  }

  function renderSourceSummary() {
    var container = document.getElementById("source-summary");
    container.textContent = "";
    setWarning("", "");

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

    if (ledger.length && pilotCount === ledger.length) {
      setWarning("开发样例 · 已从正式统计中排除", "pilot");
    }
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

  function optionNode(value, text) {
    return h("option", { text: text, attrs: { value: value } });
  }

  function fillSelect(select, options) {
    select.textContent = "";
    options.forEach(function (option) {
      select.appendChild(optionNode(option.value, option.text));
    });
  }

  function buildFilterOptions() {
    var ledger = (state.data && state.data.ledger) || [];

    var targets = [];
    var seenTargets = {};
    ledger.forEach(function (row) {
      var id = String(row.target_work_id || "");
      if (seenTargets[id]) return;
      seenTargets[id] = true;
      targets.push({ value: id, text: (row.target_title || id || "未命名代表作") + (id ? "（" + id + "）" : "") });
    });
    targets.sort(function (a, b) { return a.text.localeCompare(b.text, "zh-CN"); });
    fillSelect(document.getElementById("filter-target"), [{ value: "all", text: "全部代表作" }].concat(targets));

    var labels = Object.keys(LABEL_NAMES);
    ledger.forEach(function (row) {
      confirmedLabels(row).forEach(function (label) {
        if (labels.indexOf(label) === -1) labels.push(label);
      });
    });
    fillSelect(document.getElementById("filter-label"), [{ value: "all", text: "全部引用性质" }]
      .concat(labels.map(function (label) {
        return { value: label, text: Object.prototype.hasOwnProperty.call(LABEL_NAMES, label) ? LABEL_NAMES[label] : label + "（未登记标签）" };
      }))
      .concat([{ value: "none", text: "无已确认引用性质" }]));

    var statuses = [];
    ledger.forEach(function (row) {
      var status = contextStatus(row);
      var value = status === null ? "missing" : status;
      if (statuses.indexOf(value) === -1) statuses.push(value);
    });
    fillSelect(document.getElementById("filter-context"), [{ value: "all", text: "全部核查状态" }]
      .concat(statuses.map(function (status) {
        if (status === "missing") return { value: "missing", text: "未知（记录缺失）" };
        return {
          value: status,
          text: Object.prototype.hasOwnProperty.call(CONTEXT_NAMES, status) ? CONTEXT_NAMES[status] : status + "（未登记取值）"
        };
      })));
  }

  function matchesFilters(row) {
    var filters = state.filters;
    if (filters.target !== "all" && String(row.target_work_id || "") !== filters.target) return false;
    if (filters.context !== "all") {
      var status = contextStatus(row);
      if ((status === null ? "missing" : status) !== filters.context) return false;
    }
    if (filters.label !== "all") {
      var labels = confirmedLabels(row);
      if (filters.label === "none") {
        if (labels.length) return false;
      } else if (labels.indexOf(filters.label) === -1) {
        return false;
      }
    }
    if (filters.source === "formal" && isPilot(row)) return false;
    if (filters.source === "pilot" && !isPilot(row)) return false;
    return true;
  }

  function renderSpotlight() {
    var body = document.getElementById("spotlight-body");
    var note = document.getElementById("spotlight-note");
    body.textContent = "";
    note.textContent = "";

    if (!state.data) {
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var ledger = state.data.ledger || [];
    var rows = ledger.filter(matchesFilters);
    var index = -1;
    var occurrence = null;

    for (var cursor = 0; cursor < rows.length; cursor += 1) {
      var candidate = displayableOccurrence(rows[cursor]);
      if (candidate) {
        index = cursor;
        occurrence = candidate;
        break;
      }
    }

    if (index === -1) {
      body.appendChild(h("div", { className: "empty" }, [
        h("p", {
          text: rows.length
            ? "当前视图的论文对都没有可展示的正文短引。"
            : "当前筛选没有论文对。"
        }),
        h("p", { className: "empty-hint" }, [
          rows.length
            ? h("a", { text: "在证据账本中查看缺失说明", attrs: { href: "#evidence" } })
            : h("a", { text: "调整筛选条件", attrs: { href: "#filters" } })
        ])
      ]));
      return;
    }

    var row = rows[index];
    var anchorId = pairAnchorId(index);
    var total = (row.occurrences || []).length;

    note.textContent = "当前视图共 " + rows.length + " 个论文对，此处展示第 " + (index + 1) + " 个的首处短引。";

    var children = [
      pairHead(row, { ambiguityWarning: true }),
      h("ol", { className: "occurrence-list" }, [heroStrip(row, occurrence)])
    ];

    if (total > 1) {
      children.push(h("p", { className: "spotlight-more" }, [
        h("span", { text: "该论文对共有 " + total + " 处正文引用，此处显示首处可展示短引。" }),
        h("a", {
          className: "action-link",
          text: "在证据账本中查看全部",
          attrs: { href: "#" + anchorId, "data-jump": anchorId }
        })
      ]));
    }

    children.push(h("div", { className: "spotlight-actions" }, [
      h("a", {
        className: "action action-primary",
        text: "跳到证据账本中的该论文对",
        attrs: { href: "#" + anchorId, "data-jump": anchorId }
      })
    ]));

    children.push(h("details", { className: "spotlight-details" }, [
      h("summary", { className: "action", text: "展开详情" }),
      heroDetailBody(row, occurrence)
    ]));

    body.appendChild(h("article", { className: pairClassName(row) + " pair-spotlight" }, children));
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

  function renderEvidence() {
    var body = document.getElementById("evidence-body");
    var summary = document.getElementById("filter-summary");
    body.textContent = "";

    if (!state.data) {
      summary.textContent = "";
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var ledger = state.data.ledger || [];
    var rows = ledger.filter(matchesFilters);
    var pilotShown = rows.filter(isPilot).length;

    summary.textContent = "筛选结果：" + rows.length + " / " + ledger.length + " 个论文对（其中练习样例 " + pilotShown +
      " 对）。此为当前视图计数，不改变 coverage.json 的统计口径。";

    if (!rows.length) {
      body.appendChild(h("p", { className: "empty", text: "没有符合当前筛选条件的论文对。" }));
      return;
    }

    var list = h("div", { className: "pair-list" });
    rows.forEach(function (row, index) {
      list.appendChild(pairNode(row, pairAnchorId(index)));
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
    body.textContent = "";

    if (!state.data) {
      body.appendChild(h("p", { className: "empty", text: "尚未加载数据文件。" }));
      return;
    }

    var records = state.data.ecosystem || [];
    var impact = (state.data.coverage && state.data.coverage.ecosystem_impact) || {};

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
    renderSpotlight();
    renderCoverage();
    renderEvidence();
    renderEcosystem();
  }

  function applyFilters() {
    state.filters.target = document.getElementById("filter-target").value;
    state.filters.label = document.getElementById("filter-label").value;
    state.filters.context = document.getElementById("filter-context").value;
    var checked = document.querySelector('input[name="source"]:checked');
    state.filters.source = checked ? checked.value : "all";
    renderSpotlight();
    renderEvidence();
  }

  function resetFilters() {
    document.getElementById("filter-target").value = "all";
    document.getElementById("filter-label").value = "all";
    document.getElementById("filter-context").value = "all";
    var all = document.querySelector('input[name="source"][value="all"]');
    if (all) all.checked = true;
    applyFilters();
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

  function requestedDataFile() {
    var requested = new URLSearchParams(window.location.search).get("data");
    if (!requested) return DEFAULT_DATA_FILE;
    if (/^[A-Za-z][A-Za-z0-9+.-]*:/.test(requested) || requested.indexOf("//") === 0 || requested.indexOf("..") !== -1) {
      return DEFAULT_DATA_FILE;
    }
    return requested;
  }

  function loadData() {
    var script = document.createElement("script");
    script.src = requestedDataFile();
    script.onload = function () {
      state.data = window[DATA_GLOBAL] || null;
      if (!state.data) {
        renderAll();
        showLoadFailure(script.src);
        return;
      }
      buildFilterOptions();
      renderAll();
    };
    script.onerror = function () {
      state.data = null;
      renderAll();
      showLoadFailure(script.src);
    };
    document.body.appendChild(script);
  }

  function showLoadFailure(path) {
    setWarning("未能加载数据文件 " + path +
      "。请先运行 python dashboard/build_dashboard_data.py --data-dir <后端输出目录> 生成数据文件；" +
      "开发验证可使用 ?data=data/pilot-dev-data.js 加载 pilot 样例。", "error");
  }

  document.getElementById("filter-form").addEventListener("change", applyFilters);
  document.getElementById("filter-form").addEventListener("submit", function (event) {
    event.preventDefault();
  });
  document.getElementById("filter-reset").addEventListener("click", resetFilters);
  document.addEventListener("click", function (event) {
    var trigger = event.target && event.target.closest ? event.target.closest("[data-jump]") : null;
    if (!trigger) return;
    var anchorId = trigger.getAttribute("data-jump");
    if (!document.getElementById(anchorId)) return;
    event.preventDefault();
    jumpTo(anchorId);
  });

  loadData();
})();
