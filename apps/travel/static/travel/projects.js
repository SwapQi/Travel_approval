/* 项目管理：检索、首字母排序，以及弹窗内批量新增项目的行管理与查重。 */
(function () {
  const root = document.querySelector("[data-project-admin]");
  if (root) {
    initTable(root);
  }
  initModal();

  function initTable(root) {
    const search = root.querySelector("[data-project-search]");
    const sort = root.querySelector("[data-project-sort]");
    const tbody = root.querySelector("[data-project-rows]");
    const empty = root.querySelector("[data-project-empty]");
    const count = root.querySelector("[data-project-count]");
    if (!search || !sort || !tbody || !count) return;

    const rows = Array.from(tbody.querySelectorAll("tr[data-project-no]"));
    const total = rows.length;
    const byNo = (a, b) =>
      a.dataset.projectNo.localeCompare(b.dataset.projectNo, "zh-Hans-CN", {
        sensitivity: "base",
      });
    const byName = (a, b) =>
      a.dataset.projectName.localeCompare(b.dataset.projectName, "zh-Hans-CN", {
        sensitivity: "base",
      });

    function render() {
      const keyword = search.value.trim().toLowerCase();
      const sorted = rows.slice().sort(sort.value === "name" ? byName : byNo);

      let shown = 0;
      sorted.forEach((row) => {
        const matched =
          !keyword ||
          row.dataset.projectNo.toLowerCase().includes(keyword) ||
          row.dataset.projectName.toLowerCase().includes(keyword);
        row.hidden = !matched;
        if (matched) shown += 1;
        tbody.appendChild(row);
      });

      if (total === 0) {
        count.textContent = "共 0 个项目。";
      } else if (keyword) {
        count.textContent = `筛选出 ${shown} / ${total} 个项目。`;
      } else {
        count.textContent = `共 ${total} 个项目。`;
      }
      if (empty) empty.hidden = !(keyword && shown === 0);
    }

    search.addEventListener("input", render);
    sort.addEventListener("change", render);
    render();
  }

  function initModal() {
    const modalEl = document.getElementById("projectAddModal");
    if (!modalEl) return;
    const form = modalEl.querySelector("[data-project-form]");
    const rowsBox = modalEl.querySelector("[data-project-form-rows]");
    const rowTemplate = document.querySelector("[data-project-row-template]");
    const addRowBtn = modalEl.querySelector("[data-project-add-row]");
    const errorEl = modalEl.querySelector("[data-project-form-error]");
    if (!form || !rowsBox || !rowTemplate || !addRowBtn || !errorEl) return;

    const existing = new Set();
    const existingEl = document.getElementById("project-existing-nos");
    if (existingEl) {
      try {
        JSON.parse(existingEl.textContent || "[]").forEach((no) =>
          existing.add(String(no).trim().toLowerCase())
        );
      } catch (error) {
        /* 数据异常时跳过前端查重，提交后由服务端兜底。 */
      }
    }

    function rows() {
      return Array.from(rowsBox.querySelectorAll(".t-project-form-row"));
    }

    function showError(message) {
      errorEl.textContent = message;
      errorEl.hidden = false;
    }

    function clearError() {
      errorEl.textContent = "";
      errorEl.hidden = true;
    }

    function addRow(focus) {
      const row = rowTemplate.content.firstElementChild.cloneNode(true);
      rowsBox.appendChild(row);
      if (focus) row.querySelector("input").focus();
      return row;
    }

    addRowBtn.addEventListener("click", () => {
      clearError();
      addRow(true);
    });

    rowsBox.addEventListener("click", (event) => {
      const btn = event.target.closest("[data-project-remove-row]");
      if (!btn) return;
      const row = btn.closest(".t-project-form-row");
      if (!row) return;
      clearError();
      if (rows().length === 1) {
        row.querySelectorAll("input").forEach((input) => {
          input.value = "";
        });
        return;
      }
      row.remove();
    });

    form.addEventListener("input", clearError);

    form.addEventListener("submit", (event) => {
      const filled = rows()
        .map((row) => ({
          row,
          no: row.querySelector('input[name="project_no"]').value.trim(),
          name: row.querySelector('input[name="project_name"]').value.trim(),
        }))
        .filter((item) => item.no || item.name);

      if (!filled.length) {
        event.preventDefault();
        showError("请至少填写一行项目号和项目名称。");
        return;
      }
      const missingNo = filled.find((item) => !item.no);
      if (missingNo) {
        event.preventDefault();
        showError("存在未填写项目号的行，请补全或删除该行。");
        missingNo.row.querySelector('input[name="project_no"]').focus();
        return;
      }
      const missingName = filled.find((item) => !item.name);
      if (missingName) {
        event.preventDefault();
        showError(`项目号「${missingName.no}」未填写项目名称。`);
        missingName.row.querySelector('input[name="project_name"]').focus();
        return;
      }
      const seen = new Set();
      for (const item of filled) {
        const key = item.no.toLowerCase();
        if (existing.has(key) || seen.has(key)) {
          event.preventDefault();
          showError(`项目号「${item.no}」已存在，请修改后重试。`);
          item.row.querySelector('input[name="project_no"]').focus();
          return;
        }
        seen.add(key);
      }
    });

    // 点击「新增项目」打开弹窗时清理上一次的错误提示，保证界面干净。
    document.querySelectorAll('[data-bs-target="#projectAddModal"]').forEach((btn) => {
      btn.addEventListener("click", clearError);
    });

    // 服务端校验失败后自动重新打开弹窗，红字错误已在模板中渲染。
    if (modalEl.hasAttribute("data-project-open-modal") && window.bootstrap) {
      new window.bootstrap.Modal(modalEl).show();
    }
  }
})();
