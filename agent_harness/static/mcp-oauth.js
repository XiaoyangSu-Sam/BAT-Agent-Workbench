(() => {
  if (location.pathname === "/oauth/mcp/callback") {
    history.replaceState(null, "", location.pathname);
    if ("BroadcastChannel" in window) {
      const channel = new BroadcastChannel("bat-mcp-sign-in");
      channel.postMessage("finished");
      channel.close();
    }
    return;
  }
  if ("BroadcastChannel" in window) {
    const channel = new BroadcastChannel("bat-mcp-sign-in");
    channel.onmessage = () => window.dispatchEvent(new CustomEvent("bat-mcp-credentials-changed"));
  }
  window.batMcpSignIn = async id => {
    const pop = window.open("about:blank", "_blank");
    if (!pop) throw new Error("Allow the sign-in window for Agent Lab and try again.");
    pop.opener = null;
    try {
      const result = await api("/mcp/servers/" + encodeURIComponent(id) + "/sign-in", {});
      pop.location.replace(result.authorization_url);
    } catch (failure) {
      pop.close();
      throw failure;
    }
  };
})();
