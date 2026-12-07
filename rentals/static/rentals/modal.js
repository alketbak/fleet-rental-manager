/* Booking modal and toast, shared by every page.
 *
 * - Any element with data-modal-url="..." opens that URL (an htmx partial) in the modal.
 * - The server answers form saves with HX-Trigger: reservationSaved (close + toast)
 *   or reservationChanged (status buttons). Both are re-sent as a "rc-changed" event
 *   on <body>, which pages listen to in order to refresh their data.
 */
(function () {
  "use strict";

  const modal = document.getElementById("modal");
  const RC = (window.RC = window.RC || {});

  let toastTimer = null;
  RC.toast = function (message, kind) {
    const box = document.getElementById("toast");
    box.textContent = message;
    box.className = "toast" + (kind === "error" ? " toast-error" : "");
    box.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (box.hidden = true), kind === "error" ? 7000 : 3500);
  };

  /**
   * "Are you sure?" dialog. Resolves true for "Yes", false for "No", Escape or a click outside.
   * lines: [[label, oldValue, newValue], ...] shown as "label: old → new" (just "label: new" when old is "").
   */
  const confirmBox = document.getElementById("confirm");
  RC.confirm = function ({ title, lines = [], yes = gettext("Yes, save"), no = gettext("No, put it back") }) {
    confirmBox.querySelector(".confirm-title").textContent = title;
    confirmBox.querySelector(".confirm-yes").textContent = yes;
    confirmBox.querySelector(".confirm-no").textContent = no;
    confirmBox.querySelector(".confirm-lines").replaceChildren(
      ...lines.map(([label, from, to]) => {
        const li = document.createElement("li");
        const name = document.createElement("span");
        name.className = "confirm-label";
        name.textContent = label;
        const before = document.createElement("s");
        before.textContent = from;
        const after = document.createElement("strong");
        after.textContent = to;
        if (from) li.append(name, before, " → ", after);
        else li.append(name, after); // nothing to compare: just the value
        return li;
      })
    );
    confirmBox.returnValue = "";
    return new Promise((resolve) => {
      confirmBox.addEventListener("close", () => resolve(confirmBox.returnValue === "ok"), { once: true });
      confirmBox.showModal(); // focus starts on "No", so a stray Enter doesn't save
    });
  };
  confirmBox.addEventListener("click", (e) => {
    if (e.target === confirmBox) confirmBox.close();
  });

  RC.modal = modal;
  RC.openModal = function (url) {
    htmx.ajax("GET", url, { target: "#modal-body", swap: "innerHTML" }).then(() => {
      if (!modal.open) modal.showModal();
      const first = modal.querySelector("input:not([type=hidden]):not([disabled]), select:not([disabled])");
      if (first && !first.value) first.focus();
    });
  };

  document.addEventListener("click", (e) => {
    const opener = e.target.closest("[data-modal-url]");
    const link = e.target.closest("a[href]");
    if (opener && link && link !== opener && opener.contains(link)) return; // e.g. a phone link in a clickable row
    if (opener) {
      e.preventDefault();
      RC.openModal(opener.dataset.modalUrl);
    }
  });

  // Click on the backdrop closes the modal.
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.close();
  });

  // After the server re-renders the modal (errors, status change), show its top where messages are.
  document.body.addEventListener("htmx:afterSwap", (e) => {
    if (e.detail.target.id === "modal-body") modal.scrollTop = 0;
  });

  // Booking form: choosing the pickup time also fills an empty return time (usually the same time).
  // Capture phase, so the free-car list that this change reloads already sees the return time.
  document.addEventListener(
    "change",
    (e) => {
      if (e.target.id !== "id_pickup_at_time") return;
      const returnTime = document.getElementById("id_return_at_time");
      if (returnTime && !returnTime.value && !returnTime.disabled && e.target.value) returnTime.value = e.target.value;
    },
    true
  );

  const changed = () => document.body.dispatchEvent(new CustomEvent("rc-changed"));
  document.body.addEventListener("reservationSaved", (e) => {
    modal.close();
    RC.toast(e.detail.value);
    changed();
  });
  document.body.addEventListener("reservationChanged", changed);
})();
