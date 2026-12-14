(() => {
  const form = document.getElementById("application-form");
  if (!form) return;

  // 新建出差申请进入「出差任务审批表」时，弹出填写前须知（仅创建页提供该节点）。
  const introModal = document.getElementById("application-intro-modal");
  if (introModal && window.bootstrap) new window.bootstrap.Modal(introModal).show();

  const types = JSON.parse(document.getElementById("travel-type-options").textContent);
  const typeById = new Map(types.map((type) => [type.pk, type]));
  const travelerSearchUrl = form.dataset.travelerSearchUrl || "";

  function refresh() {
    const selected = form.querySelector('input[name="travel_type"]:checked');
    const type = selected && typeById.get(selected.value);
    document.getElementById("cost-department").value = type ? type.department : "选择出差类型后自动带出";
    document.getElementById("rail-department").textContent = type ? type.department : "待选择类型";
    document.getElementById("flow-checkers").textContent = type ? type.checkers : "选择出差类型后显示审核员";
    document.getElementById("flow-leader-title").textContent =
      type && type.skip_leader ? "领导集合有交集，跳过派差审批" : "费用承担部门领导审批";
    document.getElementById("flow-leaders").textContent =
      type && type.skip_leader ? "系统记录跳过，不产生领导审批意见" :
      type ? `${type.leaders} · 集合内任一人审批` : "无领导交集时，由费用部门领导审批";

    const rows = document.querySelectorAll("#traveler-rows tr:not([data-deleted])");
    const count = [...rows].filter((row) => row.querySelector('select[name$="-user"]')?.value).length;
    document.getElementById("traveler-count").textContent = `共 ${count} 人`;
    document.getElementById("flow-travelers").textContent = `${count} 人，按工号分别派发`;
    updateReturnRow();
  }

  // ---- 出差人员搜索选择（关联员工库：姓名模糊 / 工号精确） ----
  function hideMenu(menu) {
    menu.hidden = true;
    menu.innerHTML = "";
  }

  function placeMenu(menu, anchor, maxHeight = 220) {
    // 候选层改为 fixed 定位，避免被表格横向滚动容器裁剪，始终显示在页面最上层。
    const rect = anchor.getBoundingClientRect();
    const gap = 4;
    menu.style.left = `${rect.left}px`;
    menu.style.width = `${rect.width}px`;
    menu.hidden = false;
    const menuHeight = Math.min(menu.scrollHeight, maxHeight);
    const spaceBelow = window.innerHeight - rect.bottom - gap - 8;
    const openUp = spaceBelow < menuHeight && rect.top > spaceBelow;
    menu.style.top = openUp
      ? `${Math.max(8, rect.top - menuHeight - gap)}px`
      : `${rect.bottom + gap}px`;
  }

  function renderMenu(menu, results, query, anchor) {
    menu.innerHTML = "";
    if (!results.length) {
      const empty = document.createElement("div");
      empty.className = "t-traveler-empty";
      empty.textContent = query ? `未找到匹配「${query}」的员工` : "暂无可选人员";
      menu.append(empty);
    }
    for (const result of results) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "t-traveler-option";
      item.dataset.pk = result.pk;
      item.dataset.label = result.label;
      const name = document.createElement("strong");
      name.textContent = result.name;
      const meta = document.createElement("small");
      meta.textContent = `${result.code} · ${result.department} · ${result.position}`;
      item.append(name, meta);
      menu.append(item);
    }
    placeMenu(menu, anchor);
  }

  async function searchTravelers(search, menu, overrideQuery = null) {
    const query = (overrideQuery === null ? search.value : overrideQuery).trim();
    try {
      const response = await fetch(
        `${travelerSearchUrl}?q=${encodeURIComponent(query)}`,
        { headers: { Accept: "application/json" } },
      );
      if (!response.ok) throw new Error("search failed");
      const data = await response.json();
      renderMenu(menu, data.results || [], query, search);
    } catch {
      menu.innerHTML = "";
      const empty = document.createElement("div");
      empty.className = "t-traveler-empty";
      empty.textContent = "搜索失败，请稍后重试";
      menu.append(empty);
      placeMenu(menu, search);
    }
  }

  function setupPicker(picker) {
    if (picker.dataset.pickerReady) return;
    const select = picker.querySelector('select[name$="-user"]');
    const search = picker.querySelector("[data-traveler-search]");
    const menu = picker.querySelector("[data-traveler-menu]");
    if (!select || !search || !menu) return;
    picker.dataset.pickerReady = "true";
    // 增强模式：隐藏原生下拉，展示搜索输入；无 JS 时原生下拉仍可用。
    select.hidden = true;
    search.hidden = false;
    const selectedOption = select.selectedOptions[0];
    if (selectedOption && selectedOption.value) search.value = selectedOption.textContent.trim();

    let timer = null;
    search.addEventListener("input", () => {
      clearTimeout(timer);
      // 手动改动搜索词即视为重新选人，先撤销原选择，避免提交与可见内容不一致。
      const option = select.selectedOptions[0];
      if (option && option.value && search.value.trim() !== option.textContent.trim()) {
        select.value = "";
        refresh();
      }
      timer = setTimeout(() => searchTravelers(search, menu), 200);
    });
    search.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        const first = menu.querySelector("[data-pk]");
        if (first) first.click();
      } else if (event.key === "Escape") {
        hideMenu(menu);
      }
    });
    search.addEventListener("focus", () => {
      // 点击输入框始终展开候选层；已选人员时展示默认候选，方便直接更换。
      searchTravelers(search, menu, select.value ? "" : null);
    });
    // 按住焦点后再点击候选项，避免 blur 先收起菜单。
    menu.addEventListener("mousedown", (event) => event.preventDefault());
    menu.addEventListener("click", (event) => {
      const item = event.target.closest("[data-pk]");
      if (!item) return;
      // 原生下拉被裁剪为仅已选项，先把候选项补进 options，否则 select.value 赋值无效。
      let option = [...select.options].find((candidate) => candidate.value === item.dataset.pk);
      if (!option) {
        option = new Option(item.dataset.label || item.textContent.trim(), item.dataset.pk);
        select.add(option);
      }
      select.value = item.dataset.pk;
      search.value = item.dataset.label || item.textContent.trim();
      hideMenu(menu);
      refresh();
    });
  }

  function setupPickers(root) {
    (root || document)
      .querySelectorAll("#traveler-rows [data-traveler-picker]")
      .forEach(setupPicker);
  }

  // ---- 项目号 / 项目名称双向联动（模糊搜索 + fixed 候选层） ----
  const projectScript = document.getElementById("project-options");
  const projectData = projectScript ? JSON.parse(projectScript.textContent) : [];
  const projectNamePicker = document.querySelector(
    '[data-project-picker][data-project-field="name"]',
  );
  const projectNoPicker = document.querySelector(
    '[data-project-picker][data-project-field="no"]',
  );

  function projectValue(item, field) {
    return field === "name" ? item.project_name : item.project_no;
  }

  function filterProjects(field, query) {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return projectData;
    const key = field === "name" ? "project_name" : "project_no";
    const exact = [];
    const prefix = [];
    const contains = [];
    for (const item of projectData) {
      const value = item[key].toLowerCase();
      const alt = (field === "name" ? item.project_no : item.project_name).toLowerCase();
      if (value === keyword) exact.push(item);
      else if (value.startsWith(keyword)) prefix.push(item);
      else if (value.includes(keyword) || alt.includes(keyword)) contains.push(item);
    }
    return [...exact, ...prefix, ...contains];
  }

  function renderProjectMenu(menu, input, field, results) {
    menu.innerHTML = "";
    if (!results.length) {
      const empty = document.createElement("div");
      empty.className = "t-project-empty";
      empty.textContent = input.value.trim()
        ? `未找到匹配「${input.value.trim()}」的项目`
        : "暂无项目数据";
      menu.append(empty);
    }
    for (const item of results) {
      const option = document.createElement("button");
      option.type = "button";
      option.className = "t-project-option";
      option.dataset.projectNo = item.project_no;
      option.dataset.projectName = item.project_name;
      const primary = document.createElement("strong");
      primary.textContent = projectValue(item, field);
      const meta = document.createElement("small");
      meta.textContent = field === "name" ? item.project_no : item.project_name;
      option.append(primary, meta);
      menu.append(option);
    }
    placeMenu(menu, input, 260);
  }

  function setupProjectPicker(picker) {
    const field = picker.dataset.projectField;
    const input = picker.querySelector("input");
    const menu = picker.querySelector("[data-project-menu]");
    const partnerPicker = field === "name" ? projectNoPicker : projectNamePicker;
    const partner = partnerPicker ? partnerPicker.querySelector("input") : null;
    if (!input || !menu) return;
    let activeIndex = -1;

    function open() {
      activeIndex = -1;
      renderProjectMenu(menu, input, field, filterProjects(field, input.value));
    }

    function fillPartner(item) {
      if (!partner) return;
      partner.value = field === "name" ? item.project_no : item.project_name;
    }

    input.addEventListener("focus", open);
    input.addEventListener("click", open);
    input.addEventListener("input", () => {
      open();
      // 输入与某个项目完全一致时自动带出另一框，避免另一框仍停留在旧值。
      const keyword = input.value.trim().toLowerCase();
      if (!keyword) return;
      const exact = projectData.find(
        (item) => projectValue(item, field).toLowerCase() === keyword,
      );
      if (exact) fillPartner(exact);
    });
    input.addEventListener("keydown", (event) => {
      const options = [...menu.querySelectorAll(".t-project-option")];
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (!options.length) return;
        event.preventDefault();
        activeIndex =
          event.key === "ArrowDown"
            ? Math.min(activeIndex + 1, options.length - 1)
            : Math.max(activeIndex - 1, 0);
        options.forEach((option, index) =>
          option.classList.toggle("is-active", index === activeIndex),
        );
        options[activeIndex].scrollIntoView({ block: "nearest" });
      } else if (event.key === "Enter" && activeIndex >= 0) {
        event.preventDefault();
        options[activeIndex]?.click();
      } else if (event.key === "Escape") {
        hideMenu(menu);
      }
    });
    menu.addEventListener("mousedown", (event) => event.preventDefault());
    menu.addEventListener("click", (event) => {
      const option = event.target.closest(".t-project-option");
      if (!option) return;
      const item = {
        project_no: option.dataset.projectNo,
        project_name: option.dataset.projectName,
      };
      input.value = projectValue(item, field);
      fillPartner(item);
      hideMenu(menu);
    });
  }

  document.querySelectorAll("[data-project-picker]").forEach(setupProjectPicker);

  // ---- 交通费自动试算：行程城市/日期确定后查询 12306 并回填单人往返金额 ----
  const trafficUrl = form.dataset.trafficEstimateUrl || "";
  const trafficInput = form.querySelector('input[name="traffic_fee"]');
  const trafficStatus = document.querySelector("[data-traffic-status]");
  const departureCity = form.querySelector('select[name="departure_city"]');
  let trafficTimer = null;
  let trafficSeq = 0;

  function setTrafficStatus(text, state) {
    if (!trafficStatus) return;
    trafficStatus.textContent = text;
    trafficStatus.dataset.state = state || "";
  }

  function collectItineraryRows() {
    const rows = [];
    document.querySelectorAll("#itinerary-rows tr:not([data-deleted])").forEach((tr) => {
      const from = tr.querySelector('select[name$="-from_city"]');
      const to = tr.querySelector('select[name$="-to_city"]');
      const start = tr.querySelector('input[name$="-starts_on"]');
      const end = tr.querySelector('input[name$="-ends_on"]');
      if (!from || !to || !start || !end) return;
      if (!from.value || !to.value || !start.value) return;
      rows.push({
        from_city: from.value,
        to_city: to.value,
        starts_on: start.value,
        ends_on: end.value || start.value,
      });
    });
    return rows;
  }

  // ---- 返程行程展示 + 最后一段计费行程说明 ----
  const returnBody = document.getElementById("itinerary-return");
  const feeLegs = document.querySelector("[data-traffic-legs]");

  function selectedCityLabel(select) {
    const option = select && select.selectedOptions[0];
    return option && option.value ? option.textContent.trim() : "";
  }

  function updateReturnRow() {
    if (!returnBody) return;
    const rows = [];
    document.querySelectorAll("#itinerary-rows tr:not([data-deleted])").forEach((tr) => {
      const from = tr.querySelector('select[name$="-from_city"]');
      const to = tr.querySelector('select[name$="-to_city"]');
      const start = tr.querySelector('input[name$="-starts_on"]');
      const end = tr.querySelector('input[name$="-ends_on"]');
      if (!from || !to || !start || !end) return;
      if (!from.value || !to.value || !start.value) return;
      rows.push({
        toPk: to.value,
        from: selectedCityLabel(from),
        to: selectedCityLabel(to),
        start: start.value,
        end: end.value || start.value,
      });
    });
    const departure = form.querySelector('select[name="departure_city"]');
    if (!rows.length || !departure || !departure.value) {
      returnBody.hidden = true;
      if (feeLegs) feeLegs.hidden = true;
      return;
    }
    const departureName = selectedCityLabel(departure);
    const ordered = rows.sort((a, b) => a.start.localeCompare(b.start));
    const last = ordered[ordered.length - 1];
    if (feeLegs) {
      // 末段已回到出发城市时，最后一段计费行程就是末段本身；否则是自动补全的返程。
      feeLegs.hidden = false;
      feeLegs.textContent =
        last.toPk === departure.value
          ? `最后一段计费行程：${last.from} → ${last.to}（${last.start}）`
          : `最后一段计费行程：${last.to} → ${departureName}（返程，${last.end}）`;
    }
    // 末段已回到出发城市时行程本身已闭环，不再重复补返程。
    if (last.toPk === departure.value) {
      returnBody.hidden = true;
      return;
    }
    returnBody.hidden = false;
    returnBody.querySelector("[data-return-from]").textContent = last.to;
    returnBody.querySelector("[data-return-to]").textContent = departureName;
    returnBody.querySelector("[data-return-date]").textContent = last.end;
  }

  async function estimateTraffic() {
    if (!trafficUrl || !trafficInput) return;
    const rows = collectItineraryRows();
    if (!rows.length) {
      setTrafficStatus("填写行程后自动计算", "");
      return;
    }
    const seq = ++trafficSeq;
    setTrafficStatus("正在查询 12306 票价…", "loading");
    try {
      const token = form.querySelector('[name="csrfmiddlewaretoken"]');
      const response = await fetch(trafficUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": token ? token.value : "",
        },
        body: JSON.stringify({
          departure_city: departureCity ? departureCity.value : "",
          rows,
        }),
      });
      const data = await response.json();
      if (seq !== trafficSeq) return;
      if (data.ok) {
        trafficInput.value = data.total;
        setTrafficStatus(
          `已按 ${data.legs.length} 段行程取最高票价，1 人往返 ¥${data.total}`,
          "ok",
        );
      } else {
        setTrafficStatus(data.error || "未能获取票价，保留上次金额", "error");
      }
    } catch {
      if (seq !== trafficSeq) return;
      setTrafficStatus("查询失败，保留上次金额", "error");
    }
  }

  function scheduleTrafficEstimate() {
    clearTimeout(trafficTimer);
    trafficTimer = setTimeout(estimateTraffic, 450);
  }

  form.addEventListener("change", (event) => {
    const target = event.target;
    if (
      target.matches(
        'select[name$="-from_city"], select[name$="-to_city"], select[name="departure_city"], input[name$="-starts_on"], input[name$="-ends_on"]',
      )
    ) {
      scheduleTrafficEstimate();
    }
  });

  form.addEventListener("click", (event) => {
    const add = event.target.closest("[data-add-row]");
    if (add) {
      const kind = add.dataset.addRow;
      const prefix = kind === "itinerary" ? "itineraries" : "travelers";
      const total = form.querySelector(`[name="${prefix}-TOTAL_FORMS"]`);
      const template = document.getElementById(`${kind}-template`);
      const tbody = document.createElement("tbody");
      tbody.innerHTML = template.innerHTML.replaceAll("__prefix__", total.value);
      const row = tbody.firstElementChild;
      document.getElementById(`${kind}-rows`).append(row);
      total.value = Number(total.value) + 1;
      setupPickers();
      // 新增行的城市选择器需单独增强，否则会退回原生下拉显示「选择城市」。
      window.CityPicker?.setupAll(row);
      refresh();
      if (kind === "itinerary") scheduleTrafficEstimate();
    }
    const remove = event.target.closest("[data-remove-row]");
    if (remove) {
      const row = remove.closest("tr");
      row.querySelector('input[name$="-DELETE"]').value = "on";
      row.dataset.deleted = "true";
      refresh();
      if (row.closest("#itinerary-rows")) scheduleTrafficEstimate();
    }
  });

  document.addEventListener("click", (event) => {
    document.querySelectorAll("[data-traveler-menu]:not([hidden])").forEach((menu) => {
      if (!menu.closest("[data-traveler-picker]").contains(event.target)) hideMenu(menu);
    });
    document.querySelectorAll("[data-project-menu]:not([hidden])").forEach((menu) => {
      if (!menu.closest("[data-project-picker]").contains(event.target)) hideMenu(menu);
    });
  });

  // 候选层为 fixed 定位，页面滚动或窗口缩放时直接收起，避免悬空。
  function closeMenusOnViewportChange(event) {
    if (event.target instanceof Element && event.target.closest("[data-traveler-menu]")) return;
    if (event.target instanceof Element && event.target.closest("[data-project-menu]")) return;
    document.querySelectorAll("[data-traveler-menu]:not([hidden])").forEach(hideMenu);
    document.querySelectorAll("[data-project-menu]:not([hidden])").forEach(hideMenu);
  }
  window.addEventListener("scroll", closeMenusOnViewportChange, true);
  window.addEventListener("resize", closeMenusOnViewportChange);

  form.addEventListener("change", refresh);
  form.addEventListener("input", (event) => {
    if (event.target.type === "date") refresh();
  });
  setupPickers();
  refresh();
})();
