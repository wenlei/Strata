(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);

  const els = {
    dateLine: $("#dateLine"),
    greeting: $("#greeting"),
    openCount: $("#openCount"),
    doneToday: $("#doneToday"),
    overdueNote: $("#overdueNote"),
    progress: $("#progress"),
    progressBar: $("#progressBar"),
    themeToggle: $("#themeToggle"),
    composer: $("#composer"),
    title: $("#title"),
    due: $("#due"),
    priority: $("#priority"),
    addBtn: $("#addBtn"),
    tabs: [...document.querySelectorAll(".tab")],
    tabOpen: $("#tabOpen"),
    tabAll: $("#tabAll"),
    tabDone: $("#tabDone"),
    search: $("#search"),
    taskList: $("#taskList"),
    taskTemplate: $("#taskTemplate"),
    emptyState: $("#emptyState"),
    emptyTitle: $("#emptyTitle"),
    emptyText: $("#emptyText"),
    errorState: $("#errorState"),
    retryBtn: $("#retryBtn"),
    listFooter: $("#listFooter"),
    clearDone: $("#clearDone"),
    editDialog: $("#editDialog"),
    editForm: $("#editForm"),
    editClose: $("#editClose"),
    editTitle: $("#editTitle"),
    editNotes: $("#editNotes"),
    editDue: $("#editDue"),
    editPriority: $("#editPriority"),
    editDelete: $("#editDelete"),
    editCancel: $("#editCancel"),
    copyMcp: $("#copyMcp"),
    mcpUrl: $("#mcpUrl"),
    toast: $("#toast"),
  };

  const state = {
    tasks: [],
    stats: { total: 0, open: 0, done: 0, overdue: 0 },
    filter: "open",
    query: "",
    editingId: null,
    loaded: false,
    rendered: false,
  };

  const PRIORITY_LABELS = { 1: "高优先", 2: "中优先", 3: "低优先" };
  const DAY_MS = 86400000;
  let toastTimer = null;

  /* ---------------------------------------------------------------- *
   *  Fetch helpers
   * ---------------------------------------------------------------- */

  async function request(path, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const response = await fetch(path, { ...options, headers });
    const text = await response.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = null;
      }
    }
    if (!response.ok) {
      const message = data?.error?.message || `请求失败（${response.status}）`;
      throw new Error(message);
    }
    return data;
  }

  async function load({ silent = false } = {}) {
    try {
      const data = await request("/api/tasks?status=all");
      state.tasks = Array.isArray(data?.tasks) ? data.tasks : [];
      state.stats = data?.stats || computeStats();
      state.loaded = true;
      els.errorState.hidden = true;
      render();
      return true;
    } catch (error) {
      els.errorState.hidden = false;
      if (!state.loaded) {
        state.tasks = [];
        state.stats = computeStats();
        els.taskList.replaceChildren();
        els.emptyState.hidden = true;
        els.listFooter.hidden = true;
        updateStatsDisplay();
      }
      if (!silent) {
        toast(error.message || "连接失败", true);
      }
      return false;
    }
  }

  async function refreshQuietly() {
    if (state.editingId) {
      return;
    }
    await load({ silent: true });
  }

  /* ---------------------------------------------------------------- *
   *  Date helpers
   * ---------------------------------------------------------------- */

  function localDateKey(date) {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  }

  function parseDue(value) {
    const [year, month, day] = String(value).split("-").map(Number);
    return new Date(year, month - 1, day);
  }

  function startOfToday() {
    const now = new Date();
    return new Date(now.getFullYear(), now.getMonth(), now.getDate());
  }

  function isDoneToday(task) {
    if (task.status !== "done" || !task.completed_at) {
      return false;
    }
    const completed = new Date(task.completed_at);
    return !Number.isNaN(completed.getTime()) && localDateKey(completed) === localDateKey(new Date());
  }

  function formatShortDate(value) {
    const date = parseDue(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    const options = { month: "short", day: "numeric" };
    if (date.getFullYear() !== new Date().getFullYear()) {
      options.year = "numeric";
    }
    return new Intl.DateTimeFormat("zh-CN", options).format(date);
  }

  function formatStamp(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return "";
    }
    const options = { month: "numeric", day: "numeric" };
    if (date.getFullYear() !== new Date().getFullYear()) {
      options.year = "numeric";
    }
    return new Intl.DateTimeFormat("zh-CN", options).format(date);
  }

  function dueInfo(task) {
    if (!task.due) {
      return null;
    }
    const todayKey = localDateKey(new Date());
    if (task.status === "done") {
      return { label: formatShortDate(task.due), tone: "muted" };
    }
    if (task.due < todayKey) {
      const days = Math.round((startOfToday() - parseDue(task.due)) / DAY_MS);
      return { label: `逾期 ${Math.max(1, days)} 天`, tone: "overdue" };
    }
    if (task.due === todayKey) {
      return { label: "今天截止", tone: "today" };
    }
    const days = Math.round((parseDue(task.due) - startOfToday()) / DAY_MS);
    if (days === 1) {
      return { label: "明天截止", tone: "soon" };
    }
    if (days <= 7) {
      return { label: `${days} 天后截止`, tone: "soon" };
    }
    return { label: formatShortDate(task.due), tone: "future" };
  }

  function updateClock() {
    const now = new Date();
    els.dateLine.textContent = new Intl.DateTimeFormat("zh-CN", {
      year: "numeric",
      month: "long",
      day: "numeric",
      weekday: "long",
    })
      .format(now)
      .replace("星期", " 星期");

    const hour = now.getHours();
    let greeting = "把注意力留给真正重要的事。";
    if (hour < 5) {
      greeting = "夜深了，做完这一件就去休息。";
    } else if (hour < 9) {
      greeting = "早上好，先挑一件最重要的事。";
    } else if (hour < 12) {
      greeting = "上午好，把注意力留给真正重要的事。";
    } else if (hour < 14) {
      greeting = "中午好，吃好饭再继续。";
    } else if (hour < 18) {
      greeting = "下午好，把剩下的事情收个尾。";
    } else if (hour < 23) {
      greeting = "晚上好，今天辛苦了。";
    }
    els.greeting.textContent = greeting;
  }

  /* ---------------------------------------------------------------- *
   *  Rendering
   * ---------------------------------------------------------------- */

  function computeStats() {
    const todayKey = localDateKey(new Date());
    return {
      total: state.tasks.length,
      open: state.tasks.filter((task) => task.status !== "done").length,
      done: state.tasks.filter((task) => task.status === "done").length,
      overdue: state.tasks.filter(
        (task) => task.status === "open" && task.due && task.due < todayKey
      ).length,
    };
  }

  function updateStatsDisplay() {
    const stats = state.stats || computeStats();
    const doneToday = state.tasks.filter(isDoneToday).length;
    const total = stats.total || 0;
    const done = stats.done || 0;
    const percent = total > 0 ? Math.round((done / total) * 100) : 0;

    els.openCount.textContent = String(stats.open || 0);
    els.doneToday.textContent = String(doneToday);
    els.overdueNote.textContent = String(stats.overdue || 0);
    els.tabOpen.textContent = String(stats.open || 0);
    els.tabAll.textContent = String(total);
    els.tabDone.textContent = String(done);
    els.progressBar.style.width = `${percent}%`;
    els.progress.setAttribute("aria-valuenow", String(percent));
  }

  function filteredTasks() {
    const query = state.query.trim().toLowerCase();
    return state.tasks.filter((task) => {
      if (state.filter === "open" && task.status !== "open") {
        return false;
      }
      if (state.filter === "done" && task.status !== "done") {
        return false;
      }
      if (query) {
        const haystack = `${task.title}\n${task.notes || ""}`.toLowerCase();
        if (!haystack.includes(query)) {
          return false;
        }
      }
      return true;
    });
  }

  function emptyCopy() {
    if (state.query.trim()) {
      return ["没有找到匹配的待办", "换个关键词，或清空搜索看看。"];
    }
    if (state.tasks.length === 0) {
      return ["还没有待办", "在上方写下第一件要做的事。"];
    }
    if (state.filter === "open") {
      return ["今天清空了", "没有待办。去喝口水，或者添加下一件小事。"];
    }
    if (state.filter === "done") {
      return ["还没有完成的事", "完成一件之后，它会出现在这里。"];
    }
    return ["还没有待办", "在上方写下第一件要做的事。"];
  }

  function render() {
    const tasks = filteredTasks();
    const nodes = tasks.map(createTaskNode);
    els.taskList.replaceChildren(...nodes);

    if (state.rendered) {
      els.taskList.classList.add("no-anim");
    }
    state.rendered = true;

    updateStatsDisplay();
    updateTabs();

    const isEmpty = tasks.length === 0;
    els.emptyState.hidden = !isEmpty;
    if (isEmpty) {
      const [title, text] = emptyCopy();
      els.emptyTitle.textContent = title;
      els.emptyText.textContent = text;
    }

    const stats = state.stats || computeStats();
    els.listFooter.hidden = !(state.filter === "done" && (stats.done || 0) > 0);
    els.addBtn.disabled = els.title.value.trim().length === 0;
  }

  function updateTabs() {
    els.tabs.forEach((tab) => {
      const active = tab.dataset.filter === state.filter;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    });
  }

  function createTaskNode(task) {
    const node = els.taskTemplate.content.firstElementChild.cloneNode(true);
    node.dataset.id = task.id;
    node.classList.add(`p${task.priority || 2}`);
    if (task.status === "done") {
      node.classList.add("is-done");
    }

    const check = $(".check", node);
    check.setAttribute(
      "aria-label",
      task.status === "done" ? "标记为未完成" : "标记为已完成"
    );
    check.setAttribute("aria-pressed", String(task.status === "done"));
    check.addEventListener("click", () => toggleTask(task));

    $(".task-title", node).textContent = task.title;

    const notes = $(".task-notes", node);
    if (task.notes) {
      notes.textContent = task.notes;
    } else {
      notes.remove();
    }

    const due = dueInfo(task);
    const duePill = $(".due-pill", node);
    if (due) {
      duePill.textContent = due.label;
      duePill.classList.add(`tone-${due.tone}`);
    } else {
      duePill.remove();
    }

    const priority = $(".priority-pill", node);
    priority.textContent = PRIORITY_LABELS[task.priority] || PRIORITY_LABELS[2];
    priority.classList.add(`p${task.priority || 2}`);

    const date = $(".task-date", node);
    if (task.status === "done" && task.completed_at) {
      date.textContent = `完成于 ${formatStamp(task.completed_at)}`;
    } else {
      date.textContent = `创建于 ${formatStamp(task.created_at)}`;
    }

    $(".task-body", node).addEventListener("click", () => openEditor(task));
    $(".edit", node).addEventListener("click", (event) => {
      event.stopPropagation();
      openEditor(task);
    });
    $(".delete", node).addEventListener("click", (event) => {
      event.stopPropagation();
      removeTask(task);
    });

    return node;
  }

  function replaceTask(updated) {
    const index = state.tasks.findIndex((task) => task.id === updated.id);
    if (index >= 0) {
      state.tasks[index] = updated;
    } else {
      state.tasks.push(updated);
    }
  }

  function applyStats(stats) {
    if (stats) {
      state.stats = stats;
    } else {
      state.stats = computeStats();
    }
  }

  /* ---------------------------------------------------------------- *
   *  Actions
   * ---------------------------------------------------------------- */

  async function addTask(event) {
    event.preventDefault();
    const title = els.title.value.trim();
    if (!title) {
      els.title.focus();
      return;
    }

    const payload = { title, priority: Number(els.priority.value) };
    if (els.due.value) {
      payload.due = els.due.value;
    }

    els.addBtn.disabled = true;
    try {
      const data = await request("/api/tasks", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      replaceTask(data.task);
      applyStats(data.stats);
      els.title.value = "";
      els.due.value = "";
      if (state.filter === "done") {
        state.filter = "open";
      }
      render();
      await refreshQuietly();
      els.title.focus();
      toast("已添加");
    } catch (error) {
      toast(error.message, true);
    } finally {
      els.addBtn.disabled = els.title.value.trim().length === 0;
    }
  }

  async function toggleTask(task) {
    const done = task.status !== "done";
    task.status = done ? "done" : "open";
    task.completed_at = done ? new Date().toISOString() : null;
    state.stats = computeStats();
    render();

    try {
      const data = await request(`/api/tasks/${encodeURIComponent(task.id)}/toggle`, {
        method: "POST",
        body: JSON.stringify({ done }),
      });
      replaceTask(data.task);
      applyStats(data.stats);
      render();
      toast(done ? "完成一件，很好。" : "已重新打开");
      await refreshQuietly();
    } catch (error) {
      toast(error.message, true);
      await load({ silent: true });
    }
  }

  function openEditor(task) {
    state.editingId = task.id;
    els.editTitle.value = task.title;
    els.editNotes.value = task.notes || "";
    els.editDue.value = task.due || "";
    els.editPriority.value = String(task.priority || 2);

    if (typeof els.editDialog.showModal === "function") {
      if (!els.editDialog.open) {
        els.editDialog.showModal();
      }
    } else {
      els.editDialog.setAttribute("open", "");
    }
    requestAnimationFrame(() => {
      els.editTitle.focus();
      els.editTitle.select();
    });
  }

  function closeEditor() {
    if (els.editDialog.open && typeof els.editDialog.close === "function") {
      els.editDialog.close();
    } else {
      els.editDialog.removeAttribute("open");
    }
    state.editingId = null;
  }

  async function saveEdit(event) {
    event.preventDefault();
    if (!state.editingId) {
      return;
    }
    const title = els.editTitle.value.trim();
    if (!title) {
      els.editTitle.focus();
      return;
    }

    const taskId = state.editingId;
    const payload = {
      title,
      notes: els.editNotes.value.trim(),
      due: els.editDue.value || null,
      priority: Number(els.editPriority.value),
    };

    try {
      const data = await request(`/api/tasks/${encodeURIComponent(taskId)}`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      closeEditor();
      replaceTask(data.task);
      applyStats(data.stats);
      render();
      await refreshQuietly();
      toast("修改已保存");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function removeTask(task) {
    if (!window.confirm(`删除「${task.title}」？此操作无法撤销。`)) {
      return;
    }
    try {
      const data = await request(`/api/tasks/${encodeURIComponent(task.id)}`, {
        method: "DELETE",
      });
      if (state.editingId === task.id) {
        closeEditor();
      }
      state.tasks = state.tasks.filter((item) => item.id !== task.id);
      applyStats(data.stats);
      render();
      await refreshQuietly();
      toast("已删除");
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function clearCompleted() {
    const count = (state.stats || computeStats()).done || 0;
    if (count === 0) {
      return;
    }
    if (!window.confirm(`清除 ${count} 项已完成的待办？`)) {
      return;
    }
    try {
      const data = await request("/api/clear-completed", {
        method: "POST",
        body: "{}",
      });
      state.tasks = state.tasks.filter((task) => task.status !== "done");
      applyStats(data.stats);
      render();
      await refreshQuietly();
      toast(`已清除 ${data.deleted} 项`);
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* ---------------------------------------------------------------- *
   *  UI wiring
   * ---------------------------------------------------------------- */

  function toast(message, isError = false) {
    els.toast.textContent = message;
    els.toast.classList.toggle("is-error", isError);
    els.toast.classList.add("show");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      els.toast.classList.remove("show");
    }, 2600);
  }

  function setFilter(filter) {
    state.filter = filter;
    updateTabs();
    render();
  }

  function currentTheme() {
    const explicit = document.documentElement.dataset.theme;
    if (explicit === "dark" || explicit === "light") {
      return explicit;
    }
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function updateThemeLabel() {
    const next = currentTheme() === "dark" ? "浅色" : "深色";
    els.themeToggle.setAttribute("aria-label", `切换到${next}主题`);
    els.themeToggle.setAttribute("title", `切换到${next}主题`);
  }

  function toggleTheme() {
    const next = currentTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("todo-theme", next);
    } catch {
      /* localStorage can be unavailable in private modes; ignore. */
    }
    updateThemeLabel();
  }

  async function copyMcpUrl() {
    const url = `${window.location.origin}/mcp`;
    try {
      await navigator.clipboard.writeText(url);
      toast("MCP 地址已复制");
    } catch {
      const area = document.createElement("textarea");
      area.value = url;
      area.setAttribute("readonly", "");
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      let copied = false;
      try {
        copied = document.execCommand("copy");
      } catch {
        copied = false;
      }
      area.remove();
      toast(copied ? "MCP 地址已复制" : url, !copied);
    }
  }

  function isTyping() {
    const tag = document.activeElement?.tagName;
    return (
      ["INPUT", "TEXTAREA", "SELECT"].includes(tag) ||
      els.editDialog.open
    );
  }

  function bindEvents() {
    els.themeToggle.addEventListener("click", toggleTheme);
    els.composer.addEventListener("submit", addTask);
    els.title.addEventListener("input", () => {
      els.addBtn.disabled = els.title.value.trim().length === 0;
    });

    els.tabs.forEach((tab) => {
      tab.addEventListener("click", () => setFilter(tab.dataset.filter));
    });

    els.search.addEventListener("input", () => {
      state.query = els.search.value;
      render();
    });

    els.retryBtn.addEventListener("click", () => load());
    els.clearDone.addEventListener("click", clearCompleted);
    els.copyMcp.addEventListener("click", copyMcpUrl);

    els.editForm.addEventListener("submit", saveEdit);
    els.editClose.addEventListener("click", closeEditor);
    els.editCancel.addEventListener("click", closeEditor);
    els.editDelete.addEventListener("click", () => {
      const task = state.tasks.find((item) => item.id === state.editingId);
      if (task) {
        removeTask(task);
      }
    });
    els.editDialog.addEventListener("close", () => {
      state.editingId = null;
    });

    document.addEventListener("keydown", (event) => {
      const typing = isTyping();
      if (event.key === "/" && !typing) {
        event.preventDefault();
        els.search.focus();
        return;
      }
      if ((event.key === "n" || event.key === "N") && !typing) {
        event.preventDefault();
        els.title.focus();
        return;
      }
      if (event.key === "Escape" && document.activeElement === els.search) {
        els.search.value = "";
        state.query = "";
        render();
        els.search.blur();
      }
    });

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        refreshQuietly();
      }
    });

    window
      .matchMedia("(prefers-color-scheme: dark)")
      .addEventListener?.("change", updateThemeLabel);
  }

  function init() {
    let savedTheme = null;
    try {
      savedTheme = localStorage.getItem("todo-theme");
    } catch {
      /* localStorage can be unavailable in private modes; ignore. */
    }
    if (savedTheme === "light" || savedTheme === "dark") {
      document.documentElement.dataset.theme = savedTheme;
    }

    els.mcpUrl.textContent = window.location.host
      ? `${window.location.host}/mcp`
      : "/mcp";

    updateClock();
    updateThemeLabel();
    bindEvents();
    render();
    load();

    window.setInterval(updateClock, 60_000);
  }

  init();
})();
