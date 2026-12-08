(() => {
  // 审批台共享弹窗：按钮通过 data-station-action / data-station-title 指定目标与标题。
  function bindStationModal(modalId, formId) {
    const modal = document.getElementById(modalId);
    const form = document.getElementById(formId);
    if (!modal || !form) return;
    modal.addEventListener("show.bs.modal", (event) => {
      const trigger = event.relatedTarget;
      if (!trigger) return;
      if (trigger.dataset.stationAction) form.action = trigger.dataset.stationAction;
      const heading = modal.querySelector(".modal-title");
      if (heading && trigger.dataset.stationTitle) {
        heading.textContent = trigger.dataset.stationTitle;
      }
      form.reset();
    });
  }

  bindStationModal("stationApproveModal", "stationApproveForm");
  bindStationModal("stationRejectModal", "stationRejectForm");
  bindStationModal("stationCheckModal", "stationCheckForm");
})();
