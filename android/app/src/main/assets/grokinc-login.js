// grok.inc Android app: password saving through the phone's password manager.
//
// The app injects this script into the board's own origin only (WebViewCompat
// addDocumentStartJavaScript with that origin), together with a message bridge
// named `grokincApp` (addWebMessageListener with the same origin). Pages from
// any other origin get neither.
//
// It relies on the board's login screen contract (see results/grok-inc/UI_CONTRACT.md
// and tests/test_android_login_bridge.py):
//   #login        the login block; visible when its class list has no "hidden"
//   #username     user name input (may be left empty)
//   #password     password input
//   #login-btn    sends POST /api/login with fetch, JSON body {"username","password"}
//
// Messages to the app:   {type:"need-login"}                      login screen is showing
//                        {type:"login-ok", username, password, fromManager}
//                        {type:"login-failed", fromManager}
// Messages from the app: {type:"fill", username, password}        fill in and sign in
(function () {
  "use strict";
  if (window.__grokincLoginBridge) return;
  window.__grokincLoginBridge = true;
  var bridge = window.grokincApp;
  if (!bridge || typeof bridge.postMessage !== "function") return;

  var askedForSaved = false;
  var fillingFromManager = false;

  function post(message) {
    try { bridge.postMessage(JSON.stringify(message)); } catch (e) { /* app gone */ }
  }

  function isLoginCall(input, init) {
    var url = typeof input === "string" ? input : (input && input.url) || "";
    var method = (init && init.method) || (input && input.method) || "GET";
    return /\/api\/login(?:[?#]|$)/.test(url) && String(method).toUpperCase() === "POST";
  }

  var originalFetch = window.fetch;
  if (typeof originalFetch === "function") {
    window.fetch = function (input, init) {
      var pending = originalFetch.apply(this, arguments);
      if (isLoginCall(input, init) && init && typeof init.body === "string") {
        var body = null;
        try { body = JSON.parse(init.body); } catch (e) { body = null; }
        // The board's login() calls fetch synchronously inside the click, so this
        // flag is still set for a click made by "fill" below, and only then.
        var fromManager = fillingFromManager;
        if (body && typeof body.password === "string" && body.password !== "") {
          pending.then(function (res) {
            if (res.ok) {
              post({
                type: "login-ok",
                username: typeof body.username === "string" ? body.username : "",
                password: body.password,
                fromManager: fromManager,
              });
            } else if (res.status === 401 || res.status === 403) {
              post({ type: "login-failed", fromManager: fromManager });
            }
          }, function () { /* network error: nothing to save */ });
        }
      }
      return pending;
    };
  }

  function setValue(input, value) {
    input.value = value;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
  }

  bridge.onmessage = function (event) {
    var message;
    try { message = JSON.parse(event.data); } catch (e) { return; }
    if (!message || message.type !== "fill" || typeof message.password !== "string") return;
    var box = document.getElementById("login");
    var user = document.getElementById("username");
    var pass = document.getElementById("password");
    var button = document.getElementById("login-btn");
    if (!box || box.classList.contains("hidden") || !pass || !button) return;
    if (user && typeof message.username === "string" && message.username !== "") {
      setValue(user, message.username);
    }
    setValue(pass, message.password);
    fillingFromManager = true;
    try { button.click(); } finally { fillingFromManager = false; }
  };

  function checkLoginShown() {
    if (askedForSaved) return;
    var box = document.getElementById("login");
    if (box && !box.classList.contains("hidden")) {
      askedForSaved = true;
      post({ type: "need-login" });
    }
  }

  function start() {
    checkLoginShown();
    new MutationObserver(checkLoginShown).observe(document.documentElement, {
      subtree: true,
      attributes: true,
      attributeFilter: ["class"],
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
