
document.addEventListener("DOMContentLoaded", () => {
  const proposeButton = document.getElementById("devpilot-propose-code");
  const prompt = document.getElementById("devpilot-prompt");
  const chat = document.getElementById("devpilot-chat");

  if (!proposeButton || !prompt || !chat) {
    console.error("DevPilot proposal elements not found.");
    return;
  }

  let currentProposal = null;
  let currentBackupId = null;
  let busy = false;

  function addProposalMessage(content) {
    const wrapper = document.createElement("div");
    wrapper.className = "flex justify-start";

    const bubble = document.createElement("div");
    bubble.className =
      "w-full max-w-[95%] rounded-lg bg-surface-container border border-outline p-4 text-on-surface";

    const heading = document.createElement("div");
    heading.className = "font-label text-xs mb-2 opacity-70";
    heading.textContent = "DEVPILOT · CODE REVIEW";

    const body = document.createElement("div");
    body.className = "text-sm whitespace-pre-wrap break-words";
    body.textContent = content;

    bubble.append(heading, body);
    wrapper.appendChild(bubble);
    chat.appendChild(wrapper);

    wrapper.scrollIntoView({ behavior: "smooth", block: "end" });

    return { wrapper, bubble, body };
  }

  async function postJSON(url, payload) {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });

    const data = await response.json();

    if (!response.ok) {
      const detail = typeof data.detail === "string"
        ? data.detail
        : JSON.stringify(data.detail || data);

      throw new Error(detail || "Request failed.");
    }

    return data;
  }

  function addText(parent, tag, content, className = "") {
    const element = document.createElement(tag);
    element.className = className;
    element.textContent = content;
    parent.appendChild(element);
    return element;
  }

  function showDiffCard(preview, changes) {
    const message = addProposalMessage(
      "Review the proposed changes below. Nothing has been modified yet."
    );

    const card = document.createElement("div");
    card.className = "mt-4 space-y-4";

    for (const item of preview.previews || []) {
      addText(
        card,
        "h3",
        item.path,
        "font-semibold text-sm break-all"
      );

      const diff = document.createElement("pre");
      diff.className =
        "p-3 rounded bg-black/30 border border-outline overflow-x-auto text-xs whitespace-pre-wrap break-words";

      diff.textContent = item.diff || "No diff available.";
      card.appendChild(diff);
    }

    const approvalNote = addText(
      card,
      "p",
      "Only approve changes after reviewing every file and the complete diff.",
      "text-xs text-on-surface-variant"
    );

    const approve = document.createElement("button");
    approve.type = "button";
    approve.textContent = "Approve and Apply Changes";
    approve.className =
      "px-4 py-2 rounded bg-primary text-on-primary text-sm font-semibold";

    const reject = document.createElement("button");
    reject.type = "button";
    reject.textContent = "Reject Proposal";
    reject.className =
      "ml-2 px-4 py-2 rounded border border-outline text-sm";

    card.append(approve, reject);
    message.bubble.appendChild(card);

    approve.addEventListener("click", async () => {
      approve.disabled = true;
      reject.disabled = true;

      try {
        const result = await postJSON("/api/project/apply", {
          changes,
          hashes: Object.fromEntries(preview.previews.map(f => [f.path, f.sha256])),
          approved: true
        });

        currentBackupId = result.backup_id;
        currentProposal = null;

        addProposalMessage(
          "Changes applied successfully.\nBackup ID: " +
          currentBackupId +
          "\nModified files: " +
          (result.modified_files || []).join(", ")
        );

        showRollbackButton();
      } catch (error) {
        addProposalMessage("Apply failed: " + error.message);
        approve.disabled = false;
        reject.disabled = false;
      }
    });

    reject.addEventListener("click", () => {
      currentProposal = null;
      card.remove();
      addProposalMessage("Proposal rejected. No changes were applied.");
    });
  }

  function showRollbackButton() {
    if (!currentBackupId) return;

    const message = addProposalMessage(
      "A backup is available if you need to restore the previous files."
    );

    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Restore Backup";
    button.className =
      "mt-3 px-4 py-2 rounded border border-outline text-sm";

    message.bubble.appendChild(button);

    button.addEventListener("click", async () => {
      if (!currentBackupId || busy) return;

      const confirmed = window.confirm(
        "Restore the files from this backup? This will overwrite their current contents."
      );

      if (!confirmed) return;

      button.disabled = true;

      try {
        const body = { backup_id: currentBackupId, approved: true };
        let result;
        try {
          result = await postJSON("/api/project/rollback", body);
        } catch (error) {
          if (!error.message.includes("Confirm again") || !window.confirm(error.message)) throw error;
          result = await postJSON("/api/project/rollback", { ...body, force: true });
        }

        addProposalMessage(
          "Rollback completed.\nRestored files: " +
          (result.restored_files || []).join(", ")
        );

        currentBackupId = null;
        button.remove();
      } catch (error) {
        addProposalMessage("Rollback failed: " + error.message);
        button.disabled = false;
      }
    });
  }

  async function generateProposal() {
    const task = prompt.value.trim();

    if (!task || busy) {
      if (!task) addProposalMessage("Describe the coding task first.");
      return;
    }

    busy = true;
    proposeButton.disabled = true;
    proposeButton.textContent = "Generating...";

    addProposalMessage("Generating a code proposal ...");

    try {
      const generated = await postJSON("/api/project/propose", {
        task
      });

      if (!generated.proposal ||
          !Array.isArray(generated.proposal.changes) ||
          generated.proposal.changes.length === 0) {
        throw new Error("The AI did not return any file changes.");
      }

      const changes = generated.proposal.changes;

      const validation = await postJSON(
        "/api/project/validate-proposal",
        { changes }
      );

      if (!validation.all_valid) {
        throw new Error(
          "Proposal validation failed. Review the backend validation results."
        );
      }

      const preview = await postJSON(
        "/api/project/diff-preview",
        { changes }
      );

      currentProposal = { changes };

      showDiffCard(preview, changes);
    } catch (error) {
      addProposalMessage("Proposal error: " + error.message);
    } finally {
      busy = false;
      proposeButton.disabled = false;
      proposeButton.innerHTML =
        '<i data-lucide="code" class="w-4 h-4" aria-hidden="true"></i><span>Generate Code Proposal</span>';

      if (window.lucide) window.lucide.createIcons();
    }
  }

  proposeButton.addEventListener("click", generateProposal);
});
