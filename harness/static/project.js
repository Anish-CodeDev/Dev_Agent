const projectName = document.body.dataset.project;
const fileTree = document.querySelector("#project-file-tree");
const previewTitle = document.querySelector("#project-preview-title");
const previewLanguage = document.querySelector("#project-preview-language");
const codePreview = document.querySelector("#project-code");
const projectList = document.querySelector("#project-list");
const toast = document.querySelector("#toast");
const chatForm = document.querySelector("#project-chat-form");
const chatInput = document.querySelector("#project-chat-input");
const chatMessages = document.querySelector("#project-chat-messages");
const chatEmpty = document.querySelector("#project-chat-empty");
const chatSubmit = document.querySelector("#project-chat-submit");
const chatSubmitLabel = document.querySelector("#project-chat-submit-label");
const chatCount = document.querySelector("#project-chat-count");
const chatStatus = document.query.querySelector("#project-chat-status");

let selectedFileButton = null;
let toastTimer;
let chatRunning = false;
let chatHistory = [];

try {
    localStorage.removeItem("dev-agent-google-api-key");
} catch (error) {
    showToast("Could not remove the old browser-stored Google API key.", true);
}

async function api(url, options = {}) {
    const { headers: suppliedHeaders = {}, ...requestOptions } = options;
    const headers = { "Content-Type": "application/json", ...suppliedHeaders };
    const response = await fetch(url, {
        ...requestOptions,
        headers,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || data.detail || `Request failed (${response.status}).`);
    return data;
}

function showToast(message, isError = false) {
    toast.textContent = message;
    toast.classList.toggle("error", isError);
    toast.classList.add("visible");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 3600);
}

function renderProjects(apps) {
    projectList.replaceChildren();
    for (const app of apps) {
        const link = document.createElement("a");
        link.className = `project-link${app.name === projectName ? " selected" : ""}`;
        link.href = `/projects/${encodeURIComponent(app.name)}`;
        const glyph = document.createElement("span");
        glyph.className = "project-glyph";
        glyph.setAttribute("aria-hidden", "true");
        glyph.textContent = "◧";
        const name = document.createElement("span");
        name.className = "project-title";
        name.textContent = app.name;
        link.append(glyph, name);
        projectList.append(link);
    }
}

function makeTreeList(nodes, depth = 0) {
    const list = document.createElement("ul");
    list.className = depth ? "tree-list nested" : "tree-list";
    list.setAttribute("role", "group");
    for (const node of nodes) {
        const entry = document.createElement("li");
        entry.className = "tree-entry";
        entry.setAttribute("role", "treeitem");
        const button = document.createElement("button");
        button.className = "tree-item";
        button.type = "button";
        const caret = document.createElement("span");
        caret.className = "tree-caret";
        caret.setAttribute("aria-hidden", "true");
        caret.textContent = node.type === "directory" ? "▾" : "";
        const icon = document.createElement("span");
        icon.className = `tree-icon${node.type === "file" ? " file" : ""}`;
        icon.setAttribute("aria-hidden", "true");
        icon.textContent = node.type === "directory" ? "▰" : "◇";
        const name = document.createElement("span");
        name.className = "tree-name";
        name.textContent = node.name;
        button.append(caret, icon, name);
        entry.append(button);

        if (node.type === "directory") {
            const children = makeTreeList(node.children || [], depth + 1);
            entry.append(children);
            button.setAttribute("aria-expanded", "true");
            button.addEventListener("click", () => {
                const expanded = button.getAttribute("aria-expanded") === "true";
                button.setAttribute("aria-expanded", String(!expanded));
                children.hidden = expanded;
                caret.textContent = expanded ? "▸" : "▾";
            });
        } else {
            button.addEventListener("click", () => {
                if (selectedFileButton) selectedFileButton.classList.remove("selected");
                button.classList.add("selected");
                selectedFileButton = button;
                loadFile(node.path);
            });
        }
        list.append(entry);
    }
    return list;
}

async function loadProjectTree() {
    fileTree.replaceChildren();
    const loading = document.createElement("div");
    loading.className = "tree-empty";
    loading.textContent = "Loading project files…";
    fileTree.append(loading);
    try {
        const [data, apps] = await Promise.all([
            api(`/api/apps/${encodeURIComponent(projectName)}/files`),
            api("/api/apps"),
        ]);
        document.querySelector("#project-file-count").textContent = `${data.file_count} files`;
        fileTree.replaceChildren();
        if (!data.tree.length) {
            const empty = document.createElement("div");
            empty.className = "tree-empty";
            empty.textContent = "No files are recorded for this project yet.";
            fileTree.append(empty);
        } else {
            fileTree.append(makeTreeList(data.tree));
        }
        renderProjects(apps);
    } catch (error) {
        fileTree.replaceChildren();
        const failure = document.createElement("div");
        failure.className = "tree-empty";
        failure.textContent = error.message;
        fileTree.append(failure);
        showToast(error.message, true);
    }
}

function languageFor(path) {
    const extension = path.split(".").pop().toLowerCase();
    const names = {
        css: "css", html: "html", js: "javascript", jsx: "jsx", json: "json",
        md: "markdown", py: "python", ts: "typescript", tsx: "tsx", txt: "text",
        yml: "yaml", yaml: "yaml",
    };
    return names[extension] || extension || "text";
}

async function loadFile(path) {
    previewTitle.textContent = path;
    previewLanguage.textContent = languageFor(path);
    codePreview.textContent = "Loading file…";
    const encodedPath = path.split("/").map(encodeURIComponent).join("/");
    try {
        const file = await api(`/api/apps/${encodeURIComponent(projectName)}/file/${encodedPath}`);
        codePreview.textContent = file.content;
    } catch (error) {
        codePreview.textContent = error.message;
        showToast(error.message, true);
    }
}

function appendChatMessage(role, content) {
    chatEmpty.hidden = true;
    const entry = document.createElement("div");
    entry.className = `project-chat-message role-${role}`;
    const label = document.createElement("span");
    label.className = "project-chat-role";
    label.textContent = role === "user" ? "YOU" : "DEV AGENT";
    const message = document.createElement("p");
    message.textContent = content;
    entry.append(label, message);
    chatMessages.append(entry);
    chatMessages.scrollTop = chatMessages.scrollHeight;
}

function setChatRunning(running) {
    chatRunning = running;
    chatSubmit.disabled = running || !chatInput.value.trim();
    chatInput.disabled = running;
    chatSubmitLabel.textContent = running ? "Sending…" : "Send";
    chatStatus.textContent = running ? "WORKING" : "READY";
    chatStatus.classList.toggle("working", running);
}

function updateChatComposer() {
    const length = chatInput.value.length;
    chatCount.textContent = `${length}/5000`;
    chatSubmit.disabled = chatRunning || !chatInput.value.trim();
}

async function sendProjectChat(event) {
    event.preventDefault();
    const message = chatInput.value.trim();
    if (!message || chatRunning) return;

    appendChatMessage("user", message);
    chatHistory.push({ role: "user", content: message });
    chatInput.value = "";
    updateChatComposer();
    setChatRunning(true);

    try {
        const data = await api(`/api/apps/${encodeURIComponent(projectName)}/chat`, {
            method: "POST",
            body: JSON.stringify({
                message,
                history: chatHistory.slice(0, -1).slice(-20),
            }),
        });
        appendChatMessage("assistant", data.reply);
        chatHistory.push({ role: "assistant", content: data.reply });
        chatHistory = chatHistory.slice(-20);
    } catch (error) {
        appendChatMessage("assistant", error.message);
        showToast(error.message, true);
    } finally {
        setChatRunning(false);
        chatInput.focus();
    }
}

chatForm.addEventListener("submit", sendProjectChat);
chatInput.addEventListener("input", updateChatComposer);
chatInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        chatForm.requestSubmit();
    }
});
document.querySelector("#refresh-project-files").addEventListener("click", loadProjectTree);
loadProjectTree();
