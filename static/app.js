(() => {
  "use strict";

  const NOT_FOUND = "not found";
  const SEVERITY_ORDER = { high: 0, medium: 1, low: 2 };

  const CORE_TERMS = [
    ["monthly_payment", "Monthly payment"],
    ["down_payment", "Down payment / due at signing"],
    ["interest_rate_or_apr", "Interest rate / APR"],
    ["money_factor", "Money factor"],
    ["duration", "Duration / term"],
    ["mileage_limit", "Mileage limit"],
    ["penalties", "Penalties & late fees"],
    ["early_termination", "Early termination"],
    ["residual_value", "Residual value"],
  ];

  const SECONDARY_TERMS = [
    ["total_of_payments", "Total of payments"],
    ["purchase_option_price", "Purchase / buyout option"],
    ["start_date", "Start date"],
    ["end_date", "End date"],
    ["lessor_or_lender", "Lessor / lender"],
    ["lessee_or_borrower", "Lessee / borrower"],
  ];

  const VEHICLE_FIELDS = [
    ["year", "Year"],
    ["make", "Make"],
    ["model", "Model"],
    ["color", "Color"],
    ["vin", "VIN"],
    ["registration_number", "Registration"],
  ];

  const METHOD_LABELS = {
    pdf_text: "Digital PDF text",
    pdf_ocr: "Scanned PDF (OCR)",
    pdf_hybrid: "Hybrid PDF (text + OCR)",
    image_ocr: "Image (OCR)",
    docx: "Word document",
    txt: "Plain text",
  };

  const TYPE_LABELS = {
    lease: "Car Lease",
    loan: "Car Loan",
    rental: "Car Rental",
    unknown: "Vehicle Contract",
    non_contract: "Not a Car Contract",
  };

  // DOM refs
  const healthStatus = document.getElementById("health-status");
  const maxMbSpan = document.getElementById("max-mb");
  const dropzone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const selectedFileBar = document.getElementById("selected-file-bar");
  const selectedFilename = document.getElementById("selected-filename");
  const selectedFilesize = document.getElementById("selected-filesize");
  const clearFileBtn = document.getElementById("clear-file-btn");
  const vinToggle = document.getElementById("vin-lookup-toggle");
  const analyzeBtn = document.getElementById("analyze-btn");
  const loadingPanel = document.getElementById("loading-panel");
  const errorBanner = document.getElementById("error-banner");

  const uploadView = document.getElementById("upload-view");
  const resultsView = document.getElementById("results-view");
  const newReviewBtn = document.getElementById("new-review-btn");
  const printBtn = document.getElementById("print-btn");
  const copyAllBtn = document.getElementById("copy-all-btn");

  let selectedFile = null;
  let lastNegotiationPoints = [];
  let lastFilename = "";

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function isNotFound(value) {
    return !value || String(value).trim().toLowerCase() === NOT_FOUND;
  }

  function showError(msg) {
    errorBanner.textContent = msg;
    errorBanner.classList.remove("hidden");
  }

  function clearError() {
    errorBanner.textContent = "";
    errorBanner.classList.add("hidden");
  }

  function setSelectedFile(file) {
    clearError();
    selectedFile = file || null;
    if (selectedFile) {
      selectedFilename.textContent = selectedFile.name;
      selectedFilesize.textContent = formatBytes(selectedFile.size);
      selectedFileBar.classList.remove("hidden");
      analyzeBtn.disabled = false;
    } else {
      fileInput.value = "";
      selectedFileBar.classList.add("hidden");
      analyzeBtn.disabled = true;
    }
  }

  async function loadHealth() {
    healthStatus.innerHTML = "";
    try {
      const res = await fetch("/api/health");
      if (!res.ok) throw new Error("Health check failed");
      const data = await res.json();

      if (data.max_upload_mb) maxMbSpan.textContent = String(data.max_upload_mb);
      if (typeof data.vin_lookup_default === "boolean") {
        vinToggle.checked = data.vin_lookup_default;
      }

      healthStatus.appendChild(
        el(
          "span",
          `pill ${data.llm_configured ? "pill-ok" : "pill-high"}`,
          data.llm_configured ? "AI Ready" : "API key missing (.env)"
        )
      );
      healthStatus.appendChild(
        el(
          "span",
          `pill ${data.ocr_available ? "pill-ok" : "pill-warn"}`,
          data.ocr_available ? "OCR Ready" : "OCR unavailable"
        )
      );
    } catch {
      healthStatus.appendChild(el("span", "pill pill-high", "Server offline"));
    }
  }

  function makeSourceDetails(sourceClause, openByDefault = false) {
    const details = el("details", "clause-toggle");
    if (openByDefault) details.open = true;
    const summary = el("summary", null, "Source clause");
    details.appendChild(summary);
    const quote = el(
      "blockquote",
      "clause-quote",
      isNotFound(sourceClause) ? "Not found in contract." : sourceClause
    );
    details.appendChild(quote);
    return details;
  }

  function makeTermCard(label, fieldObj) {
    const val = fieldObj && fieldObj.value ? fieldObj.value : NOT_FOUND;
    const src = fieldObj && fieldObj.source_clause ? fieldObj.source_clause : NOT_FOUND;
    const card = el("div", "term-card");
    card.appendChild(el("div", "term-label", label));
    card.appendChild(el("div", `term-value${isNotFound(val) ? " not-found" : ""}`, isNotFound(val) ? "not found" : val));
    if (!isNotFound(src)) {
      card.appendChild(makeSourceDetails(src));
    }
    return card;
  }

  function severityPillClass(level) {
    if (level === "high") return "pill pill-high";
    if (level === "medium") return "pill pill-warn";
    return "pill pill-ok";
  }

  async function copyText(text, btn, defaultLabel) {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
    btn.textContent = "Copied!";
    setTimeout(() => {
      btn.textContent = defaultLabel;
    }, 1800);
  }

  function renderResults(payload) {
    const { filename, analysis, fairness, extraction, vehicle_api_data: vinData, warnings } = payload;
    lastFilename = filename;
    lastNegotiationPoints = analysis.negotiation_points || [];

    // Warnings
    const warningsContainer = document.getElementById("warnings-container");
    warningsContainer.innerHTML = "";
    for (const w of warnings || []) {
      warningsContainer.appendChild(el("div", "alert alert-warn", w));
    }

    // Meta badges
    const metaBadges = document.getElementById("meta-badges");
    metaBadges.innerHTML = "";
    const typeLabel = TYPE_LABELS[analysis.contract_type] || "Vehicle Contract";
    metaBadges.appendChild(
      el("span", `pill ${analysis.is_car_contract ? "pill-info" : "pill-high"}`, typeLabel)
    );
    metaBadges.appendChild(
      el("span", "pill pill-muted", METHOD_LABELS[extraction.method] || extraction.method)
    );
    if (extraction.page_count > 1 || extraction.method.startsWith("pdf")) {
      metaBadges.appendChild(
        el("span", "pill pill-muted", `${extraction.page_count} page${extraction.page_count === 1 ? "" : "s"}`)
      );
    }

    document.getElementById("result-filename").textContent = filename;
    document.getElementById("plain-summary").textContent = analysis.plain_language_summary;

    // Score box
    const scoreBox = document.getElementById("score-box");
    const scoreNum = document.getElementById("fairness-score");
    const scoreVerdict = document.getElementById("fairness-verdict");
    scoreBox.className = "score-box";
    if (fairness.verdict === "Not Applicable") {
      scoreNum.textContent = "N/A";
      scoreVerdict.textContent = "Not applicable";
    } else {
      scoreNum.textContent = `${fairness.score}`;
      scoreVerdict.textContent = fairness.verdict;
      scoreBox.classList.add(fairness.verdict.toLowerCase());
    }

    // Key terms
    const coreGrid = document.getElementById("core-terms-grid");
    coreGrid.innerHTML = "";
    for (const [key, label] of CORE_TERMS) {
      coreGrid.appendChild(makeTermCard(label, analysis.key_terms[key]));
    }

    const secGrid = document.getElementById("secondary-terms-grid");
    secGrid.innerHTML = "";
    for (const [key, label] of SECONDARY_TERMS) {
      secGrid.appendChild(makeTermCard(label, analysis.key_terms[key]));
    }

    // Fees table
    const feesBlock = document.getElementById("fees-block");
    const feesTbody = document.getElementById("fees-tbody");
    feesTbody.innerHTML = "";
    const fees = analysis.key_terms.fees || [];
    if (fees.length > 0) {
      for (const fee of fees) {
        const tr = document.createElement("tr");
        tr.appendChild(el("td", null, fee.name));
        tr.appendChild(
          el("td", isNotFound(fee.amount) ? "not-found" : null, isNotFound(fee.amount) ? "not found" : fee.amount)
        );
        const srcTd = document.createElement("td");
        if (!isNotFound(fee.source_clause)) {
          srcTd.appendChild(makeSourceDetails(fee.source_clause));
        } else {
          srcTd.appendChild(el("span", "term-value not-found", "not found"));
        }
        tr.appendChild(srcTd);
        feesTbody.appendChild(tr);
      }
      feesBlock.classList.remove("hidden");
    } else {
      feesBlock.classList.add("hidden");
    }

    // Vehicle section
    const vehicleGrid = document.getElementById("vehicle-grid");
    vehicleGrid.innerHTML = "";
    for (const [key, label] of VEHICLE_FIELDS) {
      const val = analysis.vehicle[key] || NOT_FOUND;
      const cell = el("div", "vehicle-cell");
      cell.appendChild(el("div", "term-label", label));
      cell.appendChild(el("div", `term-value${isNotFound(val) ? " not-found" : ""}`, isNotFound(val) ? "not found" : val));
      vehicleGrid.appendChild(cell);
    }

    const vinApiBlock = document.getElementById("vin-api-block");
    vinApiBlock.innerHTML = "";
    if (vinData && Object.values(vinData).some(Boolean)) {
      vinApiBlock.appendChild(el("h4", null, "NHTSA vPIC VIN lookup"));
      const grid = el("div", "vehicle-grid");
      for (const [k, label] of [
        ["model_year", "Decoded year"],
        ["make", "Decoded make"],
        ["model", "Decoded model"],
        ["body_class", "Body class"],
        ["fuel_type", "Fuel type"],
        ["plant_country", "Plant country"],
      ]) {
        if (!vinData[k]) continue;
        const cell = el("div", "vehicle-cell");
        cell.appendChild(el("div", "term-label", label));
        cell.appendChild(el("div", "term-value", vinData[k]));
        grid.appendChild(cell);
      }
      vinApiBlock.appendChild(grid);
      vinApiBlock.classList.remove("hidden");
    } else {
      vinApiBlock.classList.add("hidden");
    }

    // Risks
    const risksList = document.getElementById("risks-list");
    risksList.innerHTML = "";
    const sortedRisks = [...(analysis.risks || [])].sort(
      (a, b) => (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9)
    );
    if (sortedRisks.length === 0) {
      risksList.appendChild(
        el(
          "div",
          "empty-state",
          analysis.is_car_contract
            ? "No specific risky clauses were flagged in the extracted text."
            : "Not applicable because this does not appear to be a car contract."
        )
      );
    } else {
      for (const risk of sortedRisks) {
        const card = el("div", `risk-card sev-${risk.severity}`);
        const head = el("div", "card-head");
        head.appendChild(el("h3", null, risk.title));
        head.appendChild(el("span", severityPillClass(risk.severity), `${risk.severity.toUpperCase()} RISK`));
        card.appendChild(head);
        card.appendChild(el("p", "card-reason", risk.reason));
        card.appendChild(makeSourceDetails(risk.source_clause));
        risksList.appendChild(card);
      }
    }

    // Automated fairness checks
    const flagsWrap = document.getElementById("fairness-flags-wrap");
    const flagsList = document.getElementById("fairness-flags-list");
    flagsList.innerHTML = "";
    const flags = fairness.flags || [];
    if (flags.length > 0) {
      for (const flag of flags) {
        const row = el("div", `risk-card sev-${flag.severity}`);
        const head = el("div", "card-head");
        head.appendChild(el("h3", null, flag.title));
        head.appendChild(el("span", severityPillClass(flag.severity), flag.severity.toUpperCase()));
        row.appendChild(head);
        row.appendChild(el("p", "card-reason", flag.reason));
        if (!isNotFound(flag.source_clause)) {
          row.appendChild(makeSourceDetails(flag.source_clause));
        }
        flagsList.appendChild(row);
      }
      flagsWrap.classList.remove("hidden");
    } else {
      flagsWrap.classList.add("hidden");
    }

    // Missing critical info
    const missingWrap = document.getElementById("missing-info-wrap");
    const missingList = document.getElementById("missing-info-list");
    missingList.innerHTML = "";
    const missingItems = analysis.missing_critical_info || [];
    if (missingItems.length > 0) {
      for (const item of missingItems) {
        missingList.appendChild(el("li", null, item));
      }
      missingWrap.classList.remove("hidden");
    } else {
      missingWrap.classList.add("hidden");
    }

    // Negotiation points
    const negList = document.getElementById("negotiation-list");
    negList.innerHTML = "";
    const sortedNeg = [...lastNegotiationPoints].sort(
      (a, b) => (SEVERITY_ORDER[a.priority] ?? 9) - (SEVERITY_ORDER[b.priority] ?? 9)
    );
    if (sortedNeg.length === 0) {
      copyAllBtn.classList.add("hidden");
      negList.appendChild(
        el(
          "div",
          "empty-state",
          analysis.is_car_contract
            ? "No specific negotiation points were suggested for this document."
            : "Upload a car lease or loan contract to receive tailored negotiation points."
        )
      );
    } else {
      copyAllBtn.classList.remove("hidden");
      for (const point of sortedNeg) {
        const card = el("div", "neg-card");
        const head = el("div", "card-head");
        head.appendChild(el("h3", null, point.topic));
        head.appendChild(el("span", severityPillClass(point.priority), `${point.priority.toUpperCase()} PRIORITY`));
        card.appendChild(head);
        card.appendChild(el("p", "card-reason", point.why));

        const wordingBox = el("div", "wording-box");
        const wordingHead = el("div", "wording-header");
        wordingHead.appendChild(el("span", "wording-label", "Suggested wording"));
        const copyBtn = el("button", "btn btn-secondary btn-sm copy-btn", "Copy");
        copyBtn.type = "button";
        copyBtn.addEventListener("click", () => copyText(point.suggested_wording, copyBtn, "Copy"));
        wordingHead.appendChild(copyBtn);
        wordingBox.appendChild(wordingHead);
        wordingBox.appendChild(el("p", "wording-text", point.suggested_wording));
        card.appendChild(wordingBox);

        if (!isNotFound(point.source_clause)) {
          card.appendChild(makeSourceDetails(point.source_clause));
        }
        negList.appendChild(card);
      }
    }

    // Show results
    uploadView.classList.add("hidden");
    resultsView.classList.remove("hidden");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function analyzeSelectedFile() {
    if (!selectedFile) return;
    clearError();
    analyzeBtn.disabled = true;
    loadingPanel.classList.remove("hidden");

    const formData = new FormData();
    formData.append("file", selectedFile);
    formData.append("lookup_vin", String(vinToggle.checked));

    try {
      const res = await fetch("/api/analyze", { method: "POST", body: formData });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Analysis failed (HTTP ${res.status}).`);
      }
      renderResults(data);
    } catch (err) {
      showError(err.message || "An unexpected error occurred while analyzing the file.");
    } finally {
      loadingPanel.classList.add("hidden");
      analyzeBtn.disabled = !selectedFile;
    }
  }

  // Events
  dropzone.addEventListener("click", () => fileInput.click());
  dropzone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener("change", () => setSelectedFile(fileInput.files[0]));

  for (const evtName of ["dragenter", "dragover"]) {
    dropzone.addEventListener(evtName, (e) => {
      e.preventDefault();
      dropzone.classList.add("drag-over");
    });
  }
  for (const evtName of ["dragleave", "drop"]) {
    dropzone.addEventListener(evtName, (e) => {
      e.preventDefault();
      dropzone.classList.remove("drag-over");
    });
  }
  dropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer && e.dataTransfer.files ? e.dataTransfer.files[0] : null;
    if (file) setSelectedFile(file);
  });

  clearFileBtn.addEventListener("click", () => setSelectedFile(null));
  analyzeBtn.addEventListener("click", analyzeSelectedFile);

  newReviewBtn.addEventListener("click", () => {
    resultsView.classList.add("hidden");
    uploadView.classList.remove("hidden");
    setSelectedFile(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  });

  printBtn.addEventListener("click", () => window.print());

  copyAllBtn.addEventListener("click", () => {
    const lines = [
      `Hello,`,
      ``,
      `Thank you for sending over ${lastFilename || "the agreement"}. Before signing, I would like to review a few items:`,
      ``,
    ];
    lastNegotiationPoints.forEach((p, idx) => {
      lines.push(`${idx + 1}. ${p.topic}: ${p.suggested_wording}`);
      lines.push(``);
    });
    lines.push(`Please let me know what adjustments can be made or share the revised paperwork.`);
    lines.push(``);
    lines.push(`Thank you!`);
    copyText(lines.join("\n"), copyAllBtn, "Copy full email draft");
  });

  loadHealth();
})();
