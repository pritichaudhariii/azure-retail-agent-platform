// StoreOps web client.
//
// A single-page app that signs the user in with Microsoft Entra ID (authorization code flow with PKCE,
// via MSAL) and calls the assistant API with the user's access token. It holds no secret: it is a public
// client, and every permission decision is made server-side from the token.

(() => {
  "use strict";

  const config = window.STOREOPS_CONFIG;
  const $ = (id) => document.getElementById(id);
  const scopes = [config.apiScope];
  let client;
  let account;

  // ---------------------------------------------------------------- authentication

  async function initAuth() {
    client = await msal.createStandardPublicClientApplication({
      auth: {
        clientId: config.clientId,
        authority: `https://login.microsoftonline.com/${config.tenantId}`,
        redirectUri: window.location.origin + "/",
      },
      // Tokens live only for the browser tab's lifetime.
      cache: { cacheLocation: "sessionStorage" },
    });
    const result = await client.handleRedirectPromise();
    account = result?.account ?? client.getAllAccounts()[0] ?? null;
    if (account) client.setActiveAccount(account);
  }

  async function accessToken() {
    try {
      return (await client.acquireTokenSilent({ scopes, account })).accessToken;
    } catch (error) {
      if (error instanceof msal.InteractionRequiredAuthError) {
        await client.acquireTokenRedirect({ scopes, account });
      }
      throw error;
    }
  }

  async function api(path, options = {}) {
    const response = await fetch(config.apiBase + path, {
      ...options,
      headers: {
        Authorization: `Bearer ${await accessToken()}`,
        ...(options.body ? { "Content-Type": "application/json" } : {}),
      },
    });
    if (!response.ok) {
      let detail = response.statusText;
      try {
        detail = (await response.json()).detail ?? detail;
      } catch {
        /* non-JSON error body */
      }
      const error = new Error(typeof detail === "string" ? detail : "The request was rejected.");
      error.status = response.status;
      throw error;
    }
    return response.json();
  }

  // ---------------------------------------------------------------- rendering

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function addMessage(role, text, extraClass) {
    const item = element("li", `message ${role}${extraClass ? " " + extraClass : ""}`);
    renderAnswerText(item, text);
    $("messages").append(item);
    item.scrollIntoView({ block: "end" });
    return item;
  }

  // Turn [doc_id#Section] markers into citation chips. Everything else is inserted as text, never HTML.
  function renderAnswerText(container, text) {
    container.replaceChildren();
    const pattern = /\[([a-z0-9-]+)#([^\]]+)\]/g;
    let last = 0;
    for (const match of text.matchAll(pattern)) {
      container.append(text.slice(last, match.index));
      const chip = element("span", "cite", match[2]);
      chip.title = match[1];
      container.append(chip);
      last = match.index + match[0].length;
    }
    container.append(text.slice(last));
  }

  function renderSources(citations) {
    const list = $("sources");
    list.replaceChildren();
    if (!citations.length) {
      list.append(element("li", "empty", "No policy search was needed for this answer."));
      return;
    }
    for (const citation of citations) {
      const item = element("li");
      item.append(element("div", "source-title", citation.section));
      item.append(element("div", "source-meta", `${citation.title} · version ${citation.version}`));
      list.append(item);
    }
  }

  function renderFacts(body, seconds) {
    $("fact-tools").textContent = body.tool_calls.length ? body.tool_calls.join(", ") : "none";
    $("fact-tokens").textContent = `${body.usage.input_tokens ?? 0} / ${body.usage.output_tokens ?? 0}`;
    $("fact-latency").textContent = `${seconds.toFixed(1)} s`;
    $("fact-trace").textContent = body.trace_id || "not traced";
  }

  // ---------------------------------------------------------------- behaviour

  async function ask(question) {
    const send = $("send");
    send.disabled = true;
    $("suggestions").hidden = true;
    addMessage("user", question);
    const pending = addMessage("assistant", "Looking that up…", "pending");
    const started = performance.now();
    try {
      const body = await api("/v1/chat", {
        method: "POST",
        body: JSON.stringify({ message: question, store_id: $("store").value || null }),
      });
      pending.classList.remove("pending");
      renderAnswerText(pending, body.answer);
      renderSources(body.citations);
      renderFacts(body, (performance.now() - started) / 1000);
    } catch (error) {
      pending.classList.remove("pending");
      pending.classList.add("failed");
      pending.textContent =
        error.status === 429
          ? "Too many requests. Wait a moment and try again."
          : `The assistant could not answer: ${error.message}`;
    } finally {
      send.disabled = false;
      $("question").focus();
    }
  }

  async function showWorkspace() {
    const me = await api("/v1/me");
    $("user-name").textContent = account.name || account.username;
    $("audiences").replaceChildren(...me.audiences.map((audience) => element("span", "badge", audience)));
    $("store").replaceChildren(
      ...me.stores.map((store) => {
        const option = element("option", "", `${store.store_id} · ${store.name}`);
        option.value = store.store_id;
        return option;
      }),
    );
    $("starting").hidden = true;
    $("session").hidden = false;
    $("workspace").hidden = false;
    $("signin").hidden = true;
    $("question").focus();
  }

  function showSignIn(message) {
    $("starting").hidden = true;
    $("signin").hidden = false;
    $("workspace").hidden = true;
    $("session").hidden = true;
    const error = $("signin-error");
    error.hidden = !message;
    error.textContent = message ?? "";
  }

  function wireEvents() {
    $("sign-in").addEventListener("click", () => client.loginRedirect({ scopes }));
    $("sign-out").addEventListener("click", () => client.logoutRedirect({ account }));
    $("composer").addEventListener("submit", (event) => {
      event.preventDefault();
      const box = $("question");
      const question = box.value.trim();
      if (!question) return;
      box.value = "";
      ask(question);
    });
    $("question").addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        $("composer").requestSubmit();
      }
    });
    for (const chip of document.querySelectorAll(".chip")) {
      chip.addEventListener("click", () => ask(chip.textContent));
    }
  }

  async function main() {
    try {
      await initAuth();
    } catch (error) {
      showSignIn(`Sign-in could not start: ${error.message}`);
      return;
    }
    wireEvents();
    if (!account) {
      showSignIn();
      return;
    }
    try {
      await showWorkspace();
    } catch (error) {
      showSignIn(
        error.status === 403
          ? `You are signed in, but not permitted to use the assistant: ${error.message}`
          : `The assistant API could not be reached: ${error.message}`,
      );
    }
  }

  main();
})();
