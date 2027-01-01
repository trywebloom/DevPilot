document.addEventListener("DOMContentLoaded", () => {
  const chat = document.getElementById("devpilot-chat");
  const prompt = document.getElementById("devpilot-prompt");
  const runButton = document.getElementById("devpilot-run-task");

  if (!chat || !prompt || !runButton) {
    console.error("DevPilot chat elements not found.");
    return;
  }

  function addMessage(role, content) {
    const wrapper = document.createElement("div");
    wrapper.className = role === "user"
      ? "flex justify-end"
      : "flex justify-start";

    const bubble = document.createElement("div");
    bubble.className = role === "user"
      ? "max-w-[85%] rounded-lg bg-primary-container text-on-primary-container p-4"
      : "max-w-[90%] rounded-lg bg-surface-container border border-outline text-on-surface p-4";

    const heading = document.createElement("div");
    heading.className = "font-label text-xs mb-2 opacity-70";
    heading.textContent = role === "user" ? "YOU" : "DEVPILOT";

    const body = document.createElement("div");
    body.className = "text-sm whitespace-pre-wrap break-words";
    body.textContent = content;

    bubble.append(heading, body);
    wrapper.appendChild(bubble);
    chat.appendChild(wrapper);

    chat.scrollIntoView({ behavior: "smooth", block: "end" });

    return { wrapper, body };
  }

  async function sendMessage() {
    const message = prompt.value.trim();

    if (!message || runButton.disabled) return;

    addMessage("user", message);
    prompt.value = "";

    runButton.disabled = true;
    runButton.textContent = "Thinking...";

    const loading = addMessage("assistant", "DevPilot is thinking...");

    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message })
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Request failed.");
      }

      if (!data.reply) {
        throw new Error("The AI returned an empty response.");
      }

      loading.body.textContent = data.reply;

    } catch (error) {
      loading.body.textContent = "Error: " + error.message;
      loading.body.classList.add("text-error");
    } finally {
      runButton.disabled = false;
      runButton.innerHTML =
        '<i data-lucide="arrow-up" class="w-4 h-4" aria-hidden="true"></i><span>Run task</span>';

      if (window.lucide) window.lucide.createIcons();
      prompt.focus();
    }
  }

  runButton.addEventListener("click", sendMessage);

  prompt.addEventListener("keydown", event => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      sendMessage();
    }
  });
});
