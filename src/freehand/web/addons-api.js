// Browser half of the add-on host: the slots an add-on script registers into. The server loads this just before
// the scripts injected for enabled add-ons.
(() => {
  "use strict";
  if (window.FreehandAddons) return;
  const words = (spec, key) => spec[key] || spec.en || spec.title || spec.id;

  function headerButton(spec) {
    const button = document.createElement("button");
    button.type = "button";
    button.id = spec.id;
    button.className = "icon " + (spec.className || "");
    if (spec.title) {
      button.title = spec.title;
      button.setAttribute("aria-label", spec.label || spec.title);
    }
    if (spec.html) button.innerHTML = spec.html;
    button.addEventListener("click", spec.onClick || (() => {}));
    const more = document.getElementById("more");
    if (more && more.parentNode) more.parentNode.insertBefore(button, more);
    else (document.querySelector(".head-tools") || document.body).appendChild(button);
    return button;
  }

  function registerPanel(spec) {
    const en = words(spec, "en"), cn = spec.cn || en;
    window.freehandPanels?.registerTab?.(spec.id, en, cn);
    window.freehandWorkbench?.registerView?.(spec.id, en, cn, spec.render);
  }

  const listen = (name, fn) => window.addEventListener("freehand-" + name, (event) => fn(event.detail));
  window.FreehandAddons = {
    headerButton,
    registerPanel,
    onSession: (fn) => listen("session", fn),
    onState: (fn) => listen("state", fn),
    onSettings: (fn) => listen("settings", fn),
  };
})();
