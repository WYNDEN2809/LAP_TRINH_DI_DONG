(() => {
  "use strict";

  const LAST_JOB_KEY = "notifi.lastJobId";
  const POLL_INTERVAL_MS = 2000;
  const POST_TIMEOUT_MS = 15000;
  const GET_TIMEOUT_MS = 8000;
  const DEMO_MODES = ["NORMAL", "FAIL_FIRST_TWO", "ALWAYS_FAIL"];

  const STATUS_META = {
    CREATED: { label: "Đã tạo", icon: "○", css: "status-badge--created" },
    QUEUED: { label: "Đang chờ", icon: "⏱", css: "status-badge--queued" },
    PROCESSING: { label: "Đang xử lý", icon: "↻", css: "status-badge--processing" },
    RETRY_WAIT: { label: "Chờ thử lại", icon: "↻", css: "status-badge--retry" },
    ACCEPTED_BY_FCM: { label: "FCM đã chấp nhận", icon: "✓", css: "status-badge--accepted" },
    FAILED: { label: "Thất bại", icon: "✕", css: "status-badge--failed" },
    UNKNOWN: { label: "Chưa rõ kết quả", icon: "?", css: "status-badge--unknown" },
  };

  const MODE_LABELS = {
    NORMAL: "Kịch bản: bình thường",
    FAIL_FIRST_TWO: "Kịch bản: lỗi 2 lần đầu",
    ALWAYS_FAIL: "Kịch bản: lỗi liên tục",
  };

  const ERROR_CODE_TEXT = {
    RETRIES_EXHAUSTED: "Thử lại quá số lần cho phép (3 lần)",
    PERMANENT_ERROR: "Lỗi vĩnh viễn từ FCM — không thử lại",
    RATE_LIMITED: "FCM yêu cầu chờ lâu hơn — đã dừng, không thử lại tự động",
    UNRECOGNIZED_ERROR: "Lỗi chưa nhận diện được — không thử lại",
    ENQUEUE_FAILED: "Không đưa được vào hàng đợi",
    JOB_LOST: "Mất công việc trong hàng đợi khi phục hồi sự cố",
  };

  const EVENT_TYPE_META = {
    DELIVERED: { label: "Đã tới máy", css: "" },
    DISPLAYED: { label: "Đã hiển thị", css: "" },
    DISPLAY_BLOCKED: { label: "Bị chặn hiển thị", css: "is-blocked" },
    OPENED: { label: "Đã mở", css: "is-opened" },
    DISMISSED: { label: "Đã vuốt tắt", css: "is-dismissed" },
  };

  const DLQ_STATUS_META = {
    PENDING: { label: "Chờ gửi lại", icon: "!", css: "status-badge--failed" },
    REPLAYED: { label: "Đã gửi lại", icon: "↻", css: "status-badge--accepted" },
    DISCARDED: { label: "Đã bỏ qua", icon: "—", css: "status-badge--unknown" },
  };

  const ERROR_SOURCE_LABELS = {
    MOCK: "Giả lập (MOCK)",
    FCM: "FCM",
    INTERNAL: "Nội bộ (INTERNAL)",
    DEVICE: "Thiết bị (DEVICE)",
  };

  const rawDeviceId = (document.body.dataset.deviceId || "").trim();
  const deviceId = rawDeviceId === "{{WEB_DEVICE_ID}}" ? "" : rawDeviceId;

  const els = {
    deviceIdBtn: document.getElementById("device-id-btn"),
    deviceShortId: document.getElementById("device-short-id"),
    deviceStatusPill: document.getElementById("device-status-pill"),
    deviceStatusIcon: document.getElementById("device-status-icon"),
    deviceStatusText: document.getElementById("device-status-text"),
    refreshDeviceBtn: document.getElementById("refresh-device-btn"),

    form: document.getElementById("notify-form"),
    formBanner: document.getElementById("form-banner"),
    titleInput: document.getElementById("title-input"),
    titleCounter: document.getElementById("title-counter"),
    titleError: document.getElementById("title-error"),
    bodyInput: document.getElementById("body-input"),
    bodyCounter: document.getElementById("body-counter"),
    bodyError: document.getElementById("body-error"),
    modeSelect: document.getElementById("mode-select"),
    modeError: document.getElementById("mode-error"),
    countInput: document.getElementById("count-input"),
    countError: document.getElementById("count-error"),
    prioritySelect: document.getElementById("priority-select"),
    submitBtn: document.getElementById("submit-btn"),
    submitBtnText: document.getElementById("submit-btn-text"),

    listBanner: document.getElementById("list-banner"),
    historyCount: document.getElementById("history-count"),
    clearAllBtn: document.getElementById("clear-all-btn"),
    notificationsTbody: document.getElementById("notifications-tbody"),
    tableFooter: document.getElementById("table-footer"),
    loadMoreBtn: document.getElementById("load-more-btn"),
    detailHeading: document.getElementById("detail-heading"),
    detailMeta: document.getElementById("detail-meta"),
    detailBody: document.getElementById("detail-body"),
    detailContent: document.getElementById("detail-content"),
    detailActions: document.getElementById("detail-actions"),
    detailRetryBtn: document.getElementById("detail-retry-btn"),
    detailRetryBtnText: document.getElementById("detail-retry-btn-text"),
    detailDeleteBtn: document.getElementById("detail-delete-btn"),
    detailDeleteBtnText: document.getElementById("detail-delete-btn-text"),

    dlqPendingCount: document.getElementById("dlq-pending-count"),
    dlqBanner: document.getElementById("dlq-banner"),
    dlqTbody: document.getElementById("dlq-tbody"),
    dlqReplayAllBtn: document.getElementById("dlq-replay-all-btn"),
    refreshDlqBtn: document.getElementById("refresh-dlq-btn"),
  };

  let pollTimerId = null;
  let isPollingList = false;
  let isPollingDlq = false;
  let isLoadingMore = false;
  let isSubmitting = false;
  let isRetrying = false;
  let isDeleting = false;
  let hasLoadedListOnce = false;
  let selectedJobId = safeReadLastJobId();
  let lastItems = [];
  let loadedLimit = 50;
  let nextCursor = null;

  function safeReadLastJobId() {
    try {
      return sessionStorage.getItem(LAST_JOB_KEY) || "";
    } catch {
      return "";
    }
  }

  function safeWriteLastJobId(jobId) {
    try {
      if (jobId) {
        sessionStorage.setItem(LAST_JOB_KEY, jobId);
      } else {
        sessionStorage.removeItem(LAST_JOB_KEY);
      }
    } catch {
      // Ignore storage failures in restricted contexts.
    }
  }

  function countTrimmedCodePoints(value) {
    return Array.from((value || "").trim()).length;
  }

  function shortId(uuid) {
    if (!uuid || uuid.length <= 12) {
      return uuid || "—";
    }
    return `${uuid.slice(0, 4)}…${uuid.slice(-4)}`;
  }

  function formatLocalHms(isoUtc) {
    if (!isoUtc) return "";
    const d = new Date(isoUtc);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("vi-VN", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  }

  function formatLocalHm(isoUtc) {
    if (!isoUtc) return "";
    const d = new Date(isoUtc);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("vi-VN", {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function setBanner(bannerEl, kind, text) {
    if (!text) {
      bannerEl.hidden = true;
      bannerEl.className = "banner";
      bannerEl.textContent = "";
      return;
    }
    bannerEl.hidden = false;
    bannerEl.className = `banner is-${kind}`;
    bannerEl.textContent = text;
  }

  function setFieldError(inputEl, errorEl, message) {
    if (!message) {
      inputEl.classList.remove("is-invalid");
      errorEl.hidden = true;
      errorEl.textContent = "";
      return;
    }
    inputEl.classList.add("is-invalid");
    errorEl.hidden = false;
    errorEl.textContent = message;
  }

  function clearAllFieldErrors() {
    setFieldError(els.titleInput, els.titleError, "");
    setFieldError(els.bodyInput, els.bodyError, "");
    setFieldError(els.modeSelect, els.modeError, "");
    setFieldError(els.countInput, els.countError, "");
  }

  function updateCounters() {
    const titleLen = countTrimmedCodePoints(els.titleInput.value);
    const bodyLen = countTrimmedCodePoints(els.bodyInput.value);

    els.titleCounter.textContent = `${titleLen}/100`;
    els.titleCounter.classList.toggle("is-over", titleLen > 100);

    els.bodyCounter.textContent = `${bodyLen}/500`;
    els.bodyCounter.classList.toggle("is-over", bodyLen > 500);
  }

  function setDevicePill(kind, icon, text) {
    els.deviceStatusPill.className = `device-status-pill is-${kind}`;
    els.deviceStatusIcon.textContent = icon;
    els.deviceStatusText.textContent = text;
  }

  async function fetchJsonWithTimeout(url, options = {}, timeoutMs = GET_TIMEOUT_MS) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, {
        ...options,
        signal: controller.signal,
      });
      let data = null;
      const contentType = response.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        data = await response.json();
      }
      return { response, data };
    } finally {
      clearTimeout(timer);
    }
  }

  async function loadDeviceStatus() {
    if (!deviceId) {
      els.deviceShortId.textContent = "chưa cấu hình";
      setDevicePill("warn", "!", "Chưa cấu hình thiết bị demo");
      return;
    }

    els.deviceShortId.textContent = shortId(deviceId);
    els.deviceIdBtn.title = `Device ID: ${deviceId} (nhấn để sao chép)`;

    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/devices/${encodeURIComponent(deviceId)}`
      );
      if (response.ok && data) {
        if (data.is_active) {
          setDevicePill("active", "✓", "Đang hoạt động");
        } else {
          setDevicePill("inactive", "●", "Chưa hoạt động");
        }
      } else if (response.status === 404) {
        setDevicePill("error", "✕", "Không tìm thấy thiết bị");
      } else {
        setDevicePill("error", "✕", "Lỗi kết nối");
      }
    } catch {
      setDevicePill("error", "✕", "Lỗi kết nối");
    }
  }

  function createStatusBadge(status) {
    const meta = STATUS_META[status] || {
      label: status || "Không rõ",
      icon: "?",
      css: "status-badge--unknown",
    };
    const span = document.createElement("span");
    span.className = `status-badge ${meta.css}`;

    const iconEl = document.createElement("span");
    iconEl.setAttribute("aria-hidden", "true");
    iconEl.textContent = meta.icon;

    const textEl = document.createElement("span");
    textEl.textContent = meta.label;

    span.appendChild(iconEl);
    span.appendChild(textEl);
    return span;
  }

  function renderTableMessage(message) {
    els.notificationsTbody.replaceChildren();
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "table-empty";
    td.textContent = message;
    tr.appendChild(td);
    els.notificationsTbody.appendChild(tr);
  }

  function renderNotificationsTable(items) {
    const count = items ? items.length : 0;
    els.historyCount.textContent = nextCursor ? `${count}+ thông báo` : `${count} thông báo`;
    els.clearAllBtn.disabled = count === 0;
    if (els.tableFooter) {
      els.tableFooter.hidden = !nextCursor;
    }
    if (!items || items.length === 0) {
      renderTableMessage("Chưa có thông báo");
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const item of items) {
      const tr = document.createElement("tr");
      if (item.id === selectedJobId) {
        tr.classList.add("is-selected");
      }

      const tdTitle = document.createElement("td");
      tdTitle.className = "col-title";
      tdTitle.textContent = item.title;

      const tdStatus = document.createElement("td");
      tdStatus.appendChild(createStatusBadge(item.status));

      const tdAttempts = document.createElement("td");
      tdAttempts.className = "col-attempts";
      tdAttempts.textContent = String(item.attempt_count ?? 0);

      const tdRetry = document.createElement("td");
      tdRetry.className = "col-retry";
      if (item.status === "RETRY_WAIT" && item.next_retry_at) {
        tdRetry.textContent = `Thử lại sớm nhất lúc ${formatLocalHms(item.next_retry_at)}`;
      } else {
        tdRetry.textContent = "—";
      }

      const tdAction = document.createElement("td");
      tdAction.className = "col-action";
      const viewBtn = document.createElement("button");
      viewBtn.type = "button";
      viewBtn.className = "btn-secondary";
      viewBtn.textContent = "Xem";
      viewBtn.addEventListener("click", () => {
        selectJob(item.id);
      });
      tdAction.appendChild(viewBtn);

      tr.appendChild(tdTitle);
      tr.appendChild(tdStatus);
      tr.appendChild(tdAttempts);
      tr.appendChild(tdRetry);
      tr.appendChild(tdAction);
      fragment.appendChild(tr);
    }

    els.notificationsTbody.replaceChildren(fragment);
  }

  function buildTimelineStepElement(nodeClass, nodeIcon, titleText, subText) {
    const step = document.createElement("div");
    step.className = "timeline-step";

    const node = document.createElement("div");
    node.className = `timeline-node ${nodeClass}`;
    node.setAttribute("aria-hidden", "true");
    node.textContent = nodeIcon;

    const textWrap = document.createElement("div");
    textWrap.className = "timeline-step-text";

    const titleEl = document.createElement("div");
    titleEl.className = "timeline-step-title";
    titleEl.textContent = titleText;

    const subEl = document.createElement("div");
    subEl.className = "timeline-step-sub";
    subEl.textContent = subText;

    textWrap.appendChild(titleEl);
    textWrap.appendChild(subEl);
    step.appendChild(node);
    step.appendChild(textWrap);
    return step;
  }

  function buildConnectorElement(waitSeconds) {
    const conn = document.createElement("div");
    conn.className = "timeline-connector";

    const label = document.createElement("div");
    label.className = "timeline-wait-label";
    label.textContent = waitSeconds ? `Chờ ${waitSeconds} giây` : "Tiếp tục";

    const dash = document.createElement("div");
    dash.className = "timeline-dash";

    conn.appendChild(label);
    conn.appendChild(dash);
    return conn;
  }

  function renderDetail(detail, events = []) {
    if (!detail) {
      els.detailHeading.textContent = "Diễn biến";
      els.detailMeta.textContent = "";
      els.detailBody.hidden = true;
      els.detailBody.textContent = "";
      els.detailActions.hidden = true;
      if (els.detailRetryBtn) {
        els.detailRetryBtn.hidden = true;
      }
      const p = document.createElement("p");
      p.className = "detail-placeholder";
      p.textContent = "Chọn một lần gửi ở bảng trên để xem chi tiết diễn biến các lần thử.";
      els.detailContent.replaceChildren(p);
      return;
    }

    els.detailActions.hidden = false;
    if (els.detailRetryBtn) {
      els.detailRetryBtn.hidden = detail.status !== "FAILED";
      els.detailRetryBtn.disabled = isRetrying;
    }

    els.detailHeading.textContent = `Diễn biến: ${detail.title}`;
    const modeLabel = MODE_LABELS[detail.mode] || detail.mode;
    const createdHm = formatLocalHm(detail.created_at);
    els.detailMeta.textContent = `${modeLabel} · ${createdHm}`;

    els.detailBody.hidden = false;
    els.detailBody.textContent = detail.body;

    const frag = document.createDocumentFragment();
    const attempts = Array.isArray(detail.attempts) ? detail.attempts : [];

    if (attempts.length === 0) {
      const emptyTimeline = document.createElement("p");
      emptyTimeline.className = "detail-placeholder";
      emptyTimeline.textContent =
        detail.status === "FAILED"
          ? "Chưa có lần thử nào được thực hiện do lỗi đưa vào hàng đợi."
          : "Chưa có lần thử nào được thực hiện.";
      frag.appendChild(emptyTimeline);
    } else {
      const timeline = document.createElement("div");
      timeline.className = "timeline-horizontal";

      attempts.forEach((attempt, idx) => {
        const hasNextAttempt = idx < attempts.length - 1;
        const waitAfter = attempt.number === 1 ? 5 : attempt.number === 2 ? 10 : null;

        let nodeClass = "timeline-node--unknown";
        let nodeIcon = "?";
        let stepTitle = `Lần ${attempt.number} không rõ kết quả`;
        const srcLabel = attempt.error_source
          ? ERROR_SOURCE_LABELS[attempt.error_source] || attempt.error_source
          : "";

        if (attempt.result === "ACCEPTED") {
          nodeClass = "timeline-node--accepted";
          nodeIcon = "✓";
          stepTitle = `Lần ${attempt.number} FCM chấp nhận`;
        } else if (
          attempt.result === "FAILED_TEMP" ||
          attempt.result === "FAILED_PERMANENT"
        ) {
          nodeClass = "timeline-node--failed";
          nodeIcon = "✕";
          stepTitle = `Lần ${attempt.number} lỗi`;
        } else if (attempt.finished_at === null) {
          nodeClass =
            detail.status === "PROCESSING"
              ? "timeline-node--pending"
              : "timeline-node--unknown";
          nodeIcon = detail.status === "PROCESSING" ? "↻" : "?";
          stepTitle = `Lần ${attempt.number} không rõ kết quả`;
        }

        let subText = "";
        if (attempt.finished_at) {
          const ts = formatLocalHms(attempt.finished_at);
          subText = srcLabel ? `${srcLabel} · ${ts}` : ts;
        } else {
          const startedTs = formatLocalHms(attempt.started_at);
          subText = startedTs
            ? `Bắt đầu ${startedTs} · không rõ kết quả`
            : "không rõ kết quả";
        }

        timeline.appendChild(
          buildTimelineStepElement(nodeClass, nodeIcon, stepTitle, subText)
        );

        const shouldShowWait =
          attempt.result === "FAILED_TEMP" &&
          (hasNextAttempt || detail.status === "RETRY_WAIT");

        if (shouldShowWait) {
          timeline.appendChild(buildConnectorElement(waitAfter));
        } else if (hasNextAttempt) {
          timeline.appendChild(buildConnectorElement(null));
        }
      });

      if (detail.status === "RETRY_WAIT" && detail.next_retry_at) {
        const nextNum = (detail.attempt_count || attempts.length) + 1;
        timeline.appendChild(
          buildTimelineStepElement(
            "timeline-node--pending",
            "⏱",
            `Chờ thử lại lần ${nextNum}`,
            `Thử lại sớm nhất lúc ${formatLocalHms(detail.next_retry_at)}`
          )
        );
      }

      frag.appendChild(timeline);
    }

    if (detail.status === "FAILED") {
      const errorBox = document.createElement("div");
      errorBox.className = "detail-error-box";

      const errorTitle = document.createElement("div");
      errorTitle.className = "detail-error-title";
      errorTitle.textContent =
        ERROR_CODE_TEXT[detail.error_code] || "Thông báo thất bại";
      errorBox.appendChild(errorTitle);

      if (detail.error) {
        const errorTech = document.createElement("div");
        errorTech.className = "detail-error-tech";
        errorTech.textContent = detail.error;
        errorBox.appendChild(errorTech);
      }
      frag.appendChild(errorBox);
    }

    const eventsSection = document.createElement("div");
    eventsSection.className = "detail-events-section";

    const eventsTitle = document.createElement("div");
    eventsTitle.className = "detail-events-title";
    eventsTitle.textContent = "Phễu sự kiện thiết bị (Event Tracking)";
    eventsSection.appendChild(eventsTitle);

    if (Array.isArray(events) && events.length > 0) {
      const evList = document.createElement("div");
      evList.className = "detail-events-list";
      for (const ev of events) {
        const meta = EVENT_TYPE_META[ev.event_type] || { label: ev.event_type, css: "" };
        const pill = document.createElement("span");
        pill.className = `detail-event-pill ${meta.css}`.trim();
        const ts = formatLocalHms(ev.occurred_at) || formatLocalHms(ev.received_at);
        const reasonPart = ev.reason ? ` (${ev.reason})` : "";
        pill.textContent = ts ? `${meta.label}${reasonPart} · ${ts}` : `${meta.label}${reasonPart}`;
        evList.appendChild(pill);
      }
      eventsSection.appendChild(evList);
    } else {
      const emptyEv = document.createElement("div");
      emptyEv.className = "detail-events-empty";
      emptyEv.textContent = "Chưa có sự kiện phản hồi từ thiết bị Android (DELIVERED / DISPLAYED / OPENED / DISMISSED).";
      eventsSection.appendChild(emptyEv);
    }
    frag.appendChild(eventsSection);

    const disclaimer = document.createElement("div");
    disclaimer.className = "detail-disclaimer";

    const disclaimerText = document.createElement("div");
    if (detail.status === "ACCEPTED_BY_FCM") {
      disclaimerText.textContent =
        "FCM đã chấp nhận yêu cầu gửi. Điều này chưa xác nhận điện thoại đã nhận thông báo.";
    } else {
      disclaimerText.textContent =
        "FCM chấp nhận nghĩa là yêu cầu đã gửi tới FCM, chưa chắc điện thoại đã nhận.";
    }
    disclaimer.appendChild(disclaimerText);

    const disclaimerMeta = document.createElement("div");
    disclaimerMeta.className = "detail-disclaimer-meta";
    const errSuffix = detail.error_code
      ? `Mã lỗi ${detail.error_code}`
      : "Không có mã lỗi";
    const retryOrigin = detail.retried_from_id
      ? ` · Gửi lại từ ${shortId(detail.retried_from_id)}`
      : "";
    disclaimerMeta.textContent = `Mã công việc ${shortId(detail.id)} · ${errSuffix}${retryOrigin}`;
    disclaimer.appendChild(disclaimerMeta);

    frag.appendChild(disclaimer);
    els.detailContent.replaceChildren(frag);
  }

  async function loadDetail(jobId) {
    if (!jobId) {
      renderDetail(null, []);
      return;
    }

    try {
      const [detailRes, eventsRes] = await Promise.all([
        fetchJsonWithTimeout(`/notifications/${encodeURIComponent(jobId)}`),
        fetchJsonWithTimeout(`/notifications/${encodeURIComponent(jobId)}/events`).catch(() => ({
          response: { ok: false },
          data: null,
        })),
      ]);
      const { response, data } = detailRes;
      const events =
        eventsRes && eventsRes.response && eventsRes.response.ok && eventsRes.data && Array.isArray(eventsRes.data.events)
          ? eventsRes.data.events
          : [];

      if (response.ok && data) {
        if (selectedJobId === jobId) {
          renderDetail(data, events);
        }
      } else if (response.status === 404 && selectedJobId === jobId) {
        els.detailHeading.textContent = "Diễn biến";
        els.detailMeta.textContent = "";
        els.detailBody.hidden = true;
        els.detailActions.hidden = true;
        const p = document.createElement("p");
        p.className = "detail-placeholder";
        p.textContent = "Không tìm thấy thông tin chi tiết cho công việc này.";
        els.detailContent.replaceChildren(p);
      }
    } catch {
      // Keep last displayed detail while connection temporarily drops.
    }
  }

  function selectJob(jobId) {
    selectedJobId = jobId;
    safeWriteLastJobId(jobId);
    renderNotificationsTable(lastItems);
    loadDetail(jobId);
  }

  async function deleteSingleNotification(jobId) {
    if (!jobId || isDeleting) return;
    if (!window.confirm("Xóa thông báo này?")) {
      return;
    }

    isDeleting = true;
    els.detailDeleteBtn.disabled = true;
    els.detailDeleteBtnText.textContent = "Đang xóa…";
    setBanner(els.listBanner, "", "");

    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/notifications/${encodeURIComponent(jobId)}`,
        { method: "DELETE" }
      );
      if (response.ok || response.status === 404) {
        lastItems = lastItems.filter((item) => item.id !== jobId);
        if (selectedJobId === jobId) {
          selectedJobId = lastItems.length > 0 ? lastItems[0].id : "";
          safeWriteLastJobId(selectedJobId);
        }
        renderNotificationsTable(lastItems);
        if (selectedJobId) {
          await loadDetail(selectedJobId);
        } else {
          renderDetail(null);
        }
        await loadDlq();
      } else {
        setBanner(
          els.listBanner,
          "error",
          (data && typeof data.detail === "string" && data.detail) ||
            "Không xóa được thông báo."
        );
      }
    } catch {
      setBanner(els.listBanner, "error", "Không thể kết nối máy chủ khi xóa thông báo.");
    } finally {
      isDeleting = false;
      els.detailDeleteBtn.disabled = false;
      els.detailDeleteBtnText.textContent = "Xóa thông báo";
    }
  }

  async function deleteAllNotifications() {
    if (!deviceId || lastItems.length === 0 || isDeleting) return;
    if (!window.confirm("Xóa tất cả thông báo của thiết bị demo này?")) {
      return;
    }

    isDeleting = true;
    els.clearAllBtn.disabled = true;
    els.clearAllBtn.textContent = "Đang xóa…";
    setBanner(els.listBanner, "", "");

    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/notifications?device_id=${encodeURIComponent(deviceId)}`,
        { method: "DELETE" }
      );
      if (response.ok) {
        lastItems = [];
        nextCursor = null;
        loadedLimit = 50;
        selectedJobId = "";
        safeWriteLastJobId("");
        renderNotificationsTable(lastItems);
        renderDetail(null);
        await loadDlq();
      } else {
        setBanner(
          els.listBanner,
          "error",
          (data && typeof data.detail === "string" && data.detail) ||
            "Không xóa được danh sách thông báo."
        );
      }
    } catch {
      setBanner(els.listBanner, "error", "Không thể kết nối máy chủ khi xóa tất cả.");
    } finally {
      isDeleting = false;
      els.clearAllBtn.disabled = lastItems.length === 0;
      els.clearAllBtn.textContent = "Xóa tất cả";
    }
  }

  async function loadNotifications(showInitialLoading = false) {
    if (!deviceId) {
      renderTableMessage("Chưa cấu hình thiết bị demo");
      return;
    }
    if (isPollingList || isDeleting) {
      return;
    }

    isPollingList = true;
    if (showInitialLoading && !hasLoadedListOnce) {
      renderTableMessage("Đang tải…");
    }

    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/notifications?device_id=${encodeURIComponent(deviceId)}&limit=${loadedLimit}`
      );
      if (response.ok && data && Array.isArray(data.items)) {
        hasLoadedListOnce = true;
        lastItems = data.items;
        nextCursor = data.next_cursor || null;
        setBanner(els.listBanner, "", "");

        if (lastItems.length > 0) {
          const existsInList = lastItems.some((item) => item.id === selectedJobId);
          if (!selectedJobId || !existsInList) {
            selectedJobId = lastItems[0].id;
          }
        } else {
          selectedJobId = "";
          safeWriteLastJobId("");
        }
        renderNotificationsTable(lastItems);
        if (selectedJobId) {
          await loadDetail(selectedJobId);
        } else {
          renderDetail(null);
        }
      } else if (response.status === 404) {
        hasLoadedListOnce = true;
        lastItems = [];
        renderTableMessage("Không tìm thấy thiết bị demo trên máy chủ");
        setBanner(els.listBanner, "error", "Không tìm thấy thiết bị demo.");
      } else {
        setBanner(els.listBanner, "error", "Lỗi kết nối");
        if (!hasLoadedListOnce) {
          renderTableMessage("Không tải được danh sách thông báo");
        }
      }
    } catch {
      setBanner(els.listBanner, "error", "Lỗi kết nối");
      if (!hasLoadedListOnce) {
        renderTableMessage("Không tải được danh sách thông báo");
      }
    } finally {
      isPollingList = false;
    }
  }

  function validateFormClientSide() {
    clearAllFieldErrors();
    let valid = true;

    const titleLen = countTrimmedCodePoints(els.titleInput.value);
    if (titleLen < 1 || titleLen > 100) {
      setFieldError(
        els.titleInput,
        els.titleError,
        "Tiêu đề phải từ 1 đến 100 ký tự sau khi bỏ khoảng trắng hai đầu"
      );
      valid = false;
    }

    const bodyLen = countTrimmedCodePoints(els.bodyInput.value);
    if (bodyLen < 1 || bodyLen > 500) {
      setFieldError(
        els.bodyInput,
        els.bodyError,
        "Nội dung phải từ 1 đến 500 ký tự sau khi bỏ khoảng trắng hai đầu"
      );
      valid = false;
    }

    const mode = els.modeSelect.value;
    if (!["RANDOM", "NORMAL", "FAIL_FIRST_TWO", "ALWAYS_FAIL"].includes(mode)) {
      setFieldError(els.modeSelect, els.modeError, "Chế độ demo không hợp lệ");
      valid = false;
    }

    const rawCount = Number(els.countInput.value);
    if (!Number.isInteger(rawCount) || rawCount < 1 || rawCount > 50) {
      setFieldError(els.countInput, els.countError, "Số lượng phải từ 1 đến 50");
      valid = false;
    }

    return valid;
  }

  function applyServerValidationErrors(detail) {
    if (!Array.isArray(detail)) {
      setBanner(els.formBanner, "error", "Dữ liệu gửi lên không hợp lệ.");
      return;
    }
    let matchedField = false;
    for (const err of detail) {
      const loc = Array.isArray(err.loc) ? err.loc : [];
      const fieldName = loc[loc.length - 1];
      const msg = err.msg || "Giá trị không hợp lệ";
      if (fieldName === "title") {
        setFieldError(els.titleInput, els.titleError, msg);
        matchedField = true;
      } else if (fieldName === "body") {
        setFieldError(els.bodyInput, els.bodyError, msg);
        matchedField = true;
      } else if (fieldName === "mode") {
        setFieldError(els.modeSelect, els.modeError, msg);
        matchedField = true;
      }
    }
    if (!matchedField) {
      setBanner(els.formBanner, "error", "Dữ liệu gửi lên không hợp lệ.");
    }
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (isSubmitting) return;
    if (!deviceId) {
      setBanner(
        els.formBanner,
        "warn",
        "Chưa cấu hình thiết bị demo (WEB_DEVICE_ID)."
      );
      return;
    }

    setBanner(els.formBanner, "", "");
    if (!validateFormClientSide()) {
      return;
    }

    const totalCount = Number(els.countInput.value) || 1;
    const rawTitle = els.titleInput.value;
    const rawBody = els.bodyInput.value;
    const selectedMode = els.modeSelect.value;
    const selectedPriority = els.prioritySelect ? els.prioritySelect.value : "default";

    isSubmitting = true;
    els.submitBtn.disabled = true;
    els.submitBtnText.textContent =
      totalCount > 1 ? `Đang gửi 1/${totalCount}…` : "Đang gửi…";

    let sentCount = 0;
    let lastCreatedId = "";

    try {
      for (let i = 1; i <= totalCount; i++) {
        if (totalCount > 1) {
          els.submitBtnText.textContent = `Đang gửi ${i}/${totalCount}…`;
        }

        let itemTitle = rawTitle;
        if (totalCount > 1) {
          const suffix = ` (${i}/${totalCount})`;
          if (Array.from(rawTitle.trim() + suffix).length <= 100) {
            itemTitle = `${rawTitle.trimEnd()}${suffix}`;
          }
        }

        const itemMode =
          selectedMode === "RANDOM"
            ? DEMO_MODES[Math.floor(Math.random() * DEMO_MODES.length)]
            : selectedMode;

        const payload = {
          device_id: deviceId,
          title: itemTitle,
          body: rawBody,
          mode: itemMode,
          priority: selectedPriority,
        };

        const { response, data } = await fetchJsonWithTimeout(
          "/notifications",
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          },
          POST_TIMEOUT_MS
        );

        if (response.status === 202 && data && data.id) {
          sentCount += 1;
          lastCreatedId = data.id;
          safeWriteLastJobId(data.id);
          selectedJobId = data.id;
        } else if (response.status === 422) {
          applyServerValidationErrors(data && data.detail);
          if (sentCount > 0) {
            await loadNotifications(false);
          }
          return;
        } else if (response.status === 409) {
          const prefix = sentCount > 0 ? `Đã gửi ${sentCount}/${totalCount} rồi dừng: ` : "";
          setBanner(
            els.formBanner,
            "warn",
            `${prefix}Thiết bị chưa sẵn sàng, hãy mở app để đăng ký lại`
          );
          await loadDeviceStatus();
          if (sentCount > 0) {
            await loadNotifications(false);
          }
          return;
        } else if (response.status === 404) {
          setBanner(els.formBanner, "error", "Không tìm thấy thiết bị demo.");
          return;
        } else if (response.status === 503) {
          const nid = data && data.notification_id ? data.notification_id : "";
          if (nid) {
            safeWriteLastJobId(nid);
            selectedJobId = nid;
          }
          const detailText = data && typeof data.detail === "string" ? data.detail : "";
          const prefix = sentCount > 0 ? `Đã gửi ${sentCount}/${totalCount} rồi dừng: ` : "";
          if (detailText.includes("Chưa rõ")) {
            const idHint = nid ? ` (Mã công việc: ${shortId(nid)})` : "";
            setBanner(
              els.formBanner,
              "warn",
              `${prefix}Chưa rõ kết quả${idHint}. Hãy xem danh sách bên cạnh trước khi gửi lại.`
            );
          } else {
            setBanner(els.formBanner, "error", `${prefix}Không gửi được, hãy thử lại sau`);
          }
          await loadNotifications(false);
          return;
        } else {
          const prefix = sentCount > 0 ? `Đã gửi ${sentCount}/${totalCount} rồi dừng: ` : "";
          setBanner(
            els.formBanner,
            "error",
            `${prefix}${(data && typeof data.detail === "string" && data.detail) || "Không gửi được yêu cầu."}`
          );
          if (sentCount > 0) {
            await loadNotifications(false);
          }
          return;
        }
      }

      els.titleInput.value = "";
      els.bodyInput.value = "";
      els.modeSelect.value = "RANDOM";
      els.countInput.value = "1";
      updateCounters();
      clearAllFieldErrors();
      setBanner(
        els.formBanner,
        "success",
        totalCount > 1
          ? `Đã tiếp nhận ${sentCount} thông báo vào hàng đợi.`
          : `Đã tiếp nhận yêu cầu (${shortId(lastCreatedId)}).`
      );
      await loadNotifications(false);
    } catch {
      const prevJobId = safeReadLastJobId();
      const prevNote = prevJobId
        ? ` Công việc gần nhất đã lưu: ${shortId(prevJobId)}.`
        : "";
      const prefix = sentCount > 0 ? `Đã gửi ${sentCount}/${totalCount} thì gặp lỗi kết nối. ` : "";
      setBanner(
        els.formBanner,
        "warn",
        `${prefix}Chưa rõ yêu cầu đã được tiếp nhận. Hãy xem danh sách bên dưới trước khi gửi lại.${prevNote}`
      );
      await loadNotifications(false);
    } finally {
      isSubmitting = false;
      els.submitBtn.disabled = !deviceId;
      els.submitBtnText.textContent = "Gửi thông báo";
    }
  }

  function generateIdempotencyKey(prefix) {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return `${prefix}-${window.crypto.randomUUID()}`;
    }
    return `${prefix}-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
  }

  function appendDlqChip(container, text, modifierClass) {
    const chip = document.createElement("span");
    chip.className = modifierClass ? `dlq-chip ${modifierClass}` : "dlq-chip";
    chip.textContent = text;
    container.appendChild(chip);
  }

  function createDlqStatusBadge(status) {
    const meta = DLQ_STATUS_META[status] || {
      label: status || "Không rõ",
      icon: "?",
      css: "status-badge--unknown",
    };
    const span = document.createElement("span");
    span.className = `status-badge ${meta.css}`;

    const iconEl = document.createElement("span");
    iconEl.setAttribute("aria-hidden", "true");
    iconEl.textContent = meta.icon;

    const textEl = document.createElement("span");
    textEl.textContent = meta.label;

    span.appendChild(iconEl);
    span.appendChild(textEl);
    return span;
  }

  function renderDlqTable(items, pendingCount) {
    if (!els.dlqTbody || !els.dlqPendingCount) return;
    const list = Array.isArray(items) ? items : [];
    const pending = Number(pendingCount || 0);
    els.dlqPendingCount.textContent = `${pending} chờ gửi lại`;
    if (els.dlqReplayAllBtn) {
      els.dlqReplayAllBtn.disabled = pending === 0 || isRetrying;
    }

    if (list.length === 0) {
      els.dlqTbody.replaceChildren();
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 4;
      td.className = "table-empty";
      td.textContent = "Không có thông báo lỗi trong DLQ";
      tr.appendChild(td);
      els.dlqTbody.appendChild(tr);
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const item of list) {
      const tr = document.createElement("tr");

      const tdTitle = document.createElement("td");
      tdTitle.className = "col-title";
      const titleDiv = document.createElement("div");
      titleDiv.textContent = item.title;
      const subDiv = document.createElement("div");
      subDiv.className = "dlq-meta-sub";
      const replayInfo =
        item.replay_count > 0
          ? ` · Đã gửi lại ${item.replay_count} lần`
          : "";
      const devNote = item.device_is_active ? "" : " · Thiết bị chưa hoạt động";
      subDiv.textContent = `${shortId(item.notification_id)} · ${item.attempt_count} lần thử · ${formatLocalHm(item.created_at)}${replayInfo}${devNote}`;
      tdTitle.appendChild(titleDiv);
      tdTitle.appendChild(subDiv);

      const tdError = document.createElement("td");
      const errWrap = document.createElement("div");
      errWrap.className = "dlq-chips";
      appendDlqChip(errWrap, item.error_code || "FAILED", "dlq-chip--error");
      tdError.appendChild(errWrap);

      const tdStatus = document.createElement("td");
      tdStatus.appendChild(createDlqStatusBadge(item.status));

      const tdAction = document.createElement("td");
      tdAction.className = "col-action";
      const actions = document.createElement("div");
      actions.className = "row-actions";

      const retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "btn-secondary btn-compact btn-retry-outline";
      retryBtn.textContent = "Gửi lại";
      retryBtn.disabled = !item.device_is_active || isRetrying;
      if (!item.device_is_active) {
        retryBtn.title = "Thiết bị chưa hoạt động — hãy mở app để đăng ký lại";
      }
      retryBtn.addEventListener("click", () => {
        retrySingleNotification(item.notification_id, els.dlqBanner);
      });
      actions.appendChild(retryBtn);

      if (item.status === "PENDING") {
        const discardBtn = document.createElement("button");
        discardBtn.type = "button";
        discardBtn.className = "btn-secondary btn-compact";
        discardBtn.textContent = "Bỏ qua";
        discardBtn.addEventListener("click", () => {
          discardDlqItem(item.notification_id);
        });
        actions.appendChild(discardBtn);
      }

      tdAction.appendChild(actions);

      tr.appendChild(tdTitle);
      tr.appendChild(tdError);
      tr.appendChild(tdStatus);
      tr.appendChild(tdAction);
      fragment.appendChild(tr);
    }

    els.dlqTbody.replaceChildren(fragment);
  }

  async function loadDlq() {
    if (!els.dlqTbody || isPollingDlq) return;
    isPollingDlq = true;
    try {
      const query = deviceId
        ? `/dlq?device_id=${encodeURIComponent(deviceId)}&limit=50`
        : "/dlq?limit=50";
      const { response, data } = await fetchJsonWithTimeout(query);
      if (response.ok && data && Array.isArray(data.items)) {
        renderDlqTable(data.items, data.pending_count);
      }
    } catch {
      // Giữ trạng thái DLQ hiện tại khi rớt kết nối tạm thời.
    } finally {
      isPollingDlq = false;
    }
  }

  async function retrySingleNotification(jobId, targetBanner = els.listBanner) {
    if (!jobId || isRetrying) return;
    isRetrying = true;
    if (els.detailRetryBtn) {
      els.detailRetryBtn.disabled = true;
    }
    if (els.detailRetryBtnText) {
      els.detailRetryBtnText.textContent = "Đang gửi lại…";
    }
    setBanner(targetBanner, "", "");

    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/notifications/${encodeURIComponent(jobId)}/retry`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Idempotency-Key": generateIdempotencyKey("web-retry"),
          },
          body: JSON.stringify({ mode: "NORMAL" }),
        },
        POST_TIMEOUT_MS
      );

      if (response.status === 202 && data && data.id) {
        selectedJobId = data.id;
        safeWriteLastJobId(data.id);
        setBanner(
          targetBanner,
          "success",
          `Đã tạo yêu cầu gửi thử lại (${shortId(data.id)}) từ ${shortId(jobId)}.`
        );
        await Promise.all([loadNotifications(false), loadDlq()]);
      } else {
        const msg =
          (data && typeof data.detail === "string" && data.detail) ||
          "Không thể gửi thử lại thông báo.";
        setBanner(targetBanner, response.status === 409 ? "warn" : "error", msg);
      }
    } catch {
      setBanner(targetBanner, "error", "Không thể kết nối máy chủ khi gửi thử lại.");
    } finally {
      isRetrying = false;
      if (els.detailRetryBtn) {
        els.detailRetryBtn.disabled = false;
      }
      if (els.detailRetryBtnText) {
        els.detailRetryBtnText.textContent = "Gửi thử lại";
      }
    }
  }

  async function replayAllDlq() {
    if (isRetrying) return;
    if (!window.confirm("Gửi thử lại tất cả thông báo lỗi đang chờ trong DLQ?")) {
      return;
    }
    isRetrying = true;
    if (els.dlqReplayAllBtn) {
      els.dlqReplayAllBtn.disabled = true;
      els.dlqReplayAllBtn.textContent = "Đang gửi lại…";
    }
    setBanner(els.dlqBanner, "", "");

    try {
      const body = { mode: "NORMAL" };
      if (deviceId) {
        body.device_id = deviceId;
      }
      const { response, data } = await fetchJsonWithTimeout(
        "/dlq/replay",
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
        POST_TIMEOUT_MS
      );
      if (response.status === 202 && data) {
        const replayedCount = data.replayed_count || 0;
        const skippedCount = data.skipped_count || 0;
        if (replayedCount > 0 && Array.isArray(data.replayed) && data.replayed.length > 0) {
          const newest = data.replayed[data.replayed.length - 1].new_notification_id;
          selectedJobId = newest;
          safeWriteLastJobId(newest);
        }
        setBanner(
          els.dlqBanner,
          replayedCount > 0 ? "success" : "warn",
          `Đã gửi lại ${replayedCount} thông báo${skippedCount > 0 ? ` (bỏ qua ${skippedCount})` : ""}.`
        );
        await Promise.all([loadNotifications(false), loadDlq()]);
      } else {
        setBanner(
          els.dlqBanner,
          "error",
          (data && typeof data.detail === "string" && data.detail) ||
            "Không thể gửi lại danh sách DLQ."
        );
      }
    } catch {
      setBanner(els.dlqBanner, "error", "Lỗi kết nối khi gửi lại DLQ.");
    } finally {
      isRetrying = false;
      if (els.dlqReplayAllBtn) {
        els.dlqReplayAllBtn.textContent = "Gửi lại tất cả";
      }
      await loadDlq();
    }
  }

  async function discardDlqItem(jobId) {
    if (!jobId) return;
    try {
      const { response, data } = await fetchJsonWithTimeout(
        `/dlq/${encodeURIComponent(jobId)}/discard`,
        { method: "POST" }
      );
      if (response.ok) {
        setBanner(els.dlqBanner, "info", `Đã bỏ qua ${shortId(jobId)} khỏi hàng đợi lỗi.`);
        await loadDlq();
      } else {
        setBanner(
          els.dlqBanner,
          "error",
          (data && typeof data.detail === "string" && data.detail) ||
            "Không bỏ qua được bản ghi DLQ."
        );
      }
    } catch {
      setBanner(els.dlqBanner, "error", "Lỗi kết nối khi bỏ qua bản ghi DLQ.");
    }
  }

  function startPolling() {
    if (pollTimerId !== null || document.visibilityState !== "visible") {
      return;
    }
    pollTimerId = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        loadDeviceStatus();
        loadNotifications(false);
        loadDlq();
      }
    }, POLL_INTERVAL_MS);
  }

  function stopPolling() {
    if (pollTimerId !== null) {
      window.clearInterval(pollTimerId);
      pollTimerId = null;
    }
  }

  function handleVisibilityChange() {
    if (document.visibilityState === "visible") {
      loadDeviceStatus();
      loadNotifications(false);
      loadDlq();
      startPolling();
    } else {
      stopPolling();
    }
  }

  function init() {
    updateCounters();

    els.titleInput.addEventListener("input", () => {
      updateCounters();
      setFieldError(els.titleInput, els.titleError, "");
    });
    els.bodyInput.addEventListener("input", () => {
      updateCounters();
      setFieldError(els.bodyInput, els.bodyError, "");
    });
    els.modeSelect.addEventListener("change", () => {
      setFieldError(els.modeSelect, els.modeError, "");
    });
    els.countInput.addEventListener("input", () => {
      setFieldError(els.countInput, els.countError, "");
    });

    els.form.addEventListener("submit", handleSubmit);

    els.refreshDeviceBtn.addEventListener("click", async () => {
      els.refreshDeviceBtn.disabled = true;
      await Promise.all([loadDeviceStatus(), loadNotifications(false)]);
      els.refreshDeviceBtn.disabled = false;
    });

    els.clearAllBtn.addEventListener("click", deleteAllNotifications);

    if (els.loadMoreBtn) {
      els.loadMoreBtn.addEventListener("click", async () => {
        if (!deviceId || !nextCursor || isLoadingMore) return;
        isLoadingMore = true;
        els.loadMoreBtn.disabled = true;
        els.loadMoreBtn.textContent = "Đang tải…";
        try {
          if (loadedLimit < 200) {
            loadedLimit = Math.min(200, loadedLimit + 50);
            await loadNotifications(false);
          } else {
            const { response, data } = await fetchJsonWithTimeout(
              `/notifications?device_id=${encodeURIComponent(deviceId)}&limit=50&before=${encodeURIComponent(nextCursor)}`
            );
            if (response.ok && data && Array.isArray(data.items)) {
              const seen = new Set(lastItems.map((x) => x.id));
              for (const row of data.items) {
                if (!seen.has(row.id)) {
                  lastItems.push(row);
                }
              }
              nextCursor = data.next_cursor || null;
              renderNotificationsTable(lastItems);
            }
          }
        } finally {
          isLoadingMore = false;
          els.loadMoreBtn.disabled = false;
          els.loadMoreBtn.textContent = "Tải thêm thông báo cũ hơn";
        }
      });
    }

    if (els.detailRetryBtn) {
      els.detailRetryBtn.addEventListener("click", () => {
        if (selectedJobId) {
          retrySingleNotification(selectedJobId, els.listBanner);
        }
      });
    }

    els.detailDeleteBtn.addEventListener("click", () => {
      if (selectedJobId) {
        deleteSingleNotification(selectedJobId);
      }
    });

    if (els.refreshDlqBtn) {
      els.refreshDlqBtn.addEventListener("click", async () => {
        els.refreshDlqBtn.disabled = true;
        await loadDlq();
        els.refreshDlqBtn.disabled = false;
      });
    }

    if (els.dlqReplayAllBtn) {
      els.dlqReplayAllBtn.addEventListener("click", replayAllDlq);
    }

    els.deviceIdBtn.addEventListener("click", async () => {
      if (!deviceId || !navigator.clipboard) return;
      try {
        await navigator.clipboard.writeText(deviceId);
        const orig = els.deviceShortId.textContent;
        els.deviceShortId.textContent = `${orig} (đã chép)`;
        window.setTimeout(() => {
          els.deviceShortId.textContent = shortId(deviceId);
        }, 1200);
      } catch {
        // Clipboard API may be unavailable on non-HTTPS LAN origins.
      }
    });

    document.addEventListener("visibilitychange", handleVisibilityChange);

    if (!deviceId) {
      els.submitBtn.disabled = true;
      setBanner(
        els.formBanner,
        "warn",
        "Chưa cấu hình thiết bị demo. Hãy cài app, lấy Device ID và đặt WEB_DEVICE_ID trong server/.env."
      );
    }

    loadDeviceStatus();
    loadNotifications(true);
    loadDlq();
    if (document.visibilityState === "visible") {
      startPolling();
    }
  }

  init();
})();
