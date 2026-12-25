const projectName = document.body.dataset.project;
const projectList = document.querySelector("#project-list");
const chatHistory = document.querySelector("#chat-history");
const chatEmpty = document.querySelector("#chat-empty");
const chatForm = document.querySelector("#chat-form");
const chatInput = document.querySelector("#chat-input");
const chatSubmit = document.querySelector("#chat-submit");
const chatSubmitLabel = document.querySelector("#chat-submit-label");
const chatCharCount = document.querySelector("#chat-char-count");
const chatStatus = document.querySelector("#chat-status");
const toast = document.querySelector("#toast");

const history = [];
let toastTimer;
let projectLogStream;

async function api(url, options = {}) {
    const response = await fetch(url, {
        ...options,
        headers: {
            "Content-Type": "application/json",
            ...(options.headers || {}),
        },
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

async function loadProjects() {
    try {
        renderProjects(await api("/api/apps"));
    } catch (error) {
        projectList.textContent = error.message;
        showToast(error.message, true);
    }
}

function appendMessage(role, content) {
    const entry = document.createElement("div");
    entry.className = `activity-log-entry role-${role}`;
    const label = document.createElement("span");
    label.className = "activity-log-role";
    label.textContent = role === "user" ? "YOU" : "PROJECT ASSISTANT";
    const message = document.createElement("span");
    message.className = "activity-log-content";
    message.textContent = content;
    entry.append(label, message);
    chatHistory.append(entry);
    chatHistory.scrollTop = chatHistory.scrollHeight;
}

function appendRedisMessage(entry) {
    if (
        !entry
        || typeof entry.role !== "string"
        || typeof entry.content !== "string"
    ) {
        showToast("Received an invalid project chat log entry.", true);
        return;
    }

    const role = entry.role === "User"
        ? "user"
        : entry.role === "Project Assistant"
            ? "assistant"
            : null;
    if (!role) {
        showToast("Received an unsupported project chat log entry.", true);
        return;
    }

    chatEmpty.hidden = true;
    appendMessage(role, entry.content);
}

function connectProjectLogStream() {
    projectLogStream = new EventSource(
        `/api/apps/${encodeURIComponent(projectName)}/chat/logs`,
    );
    projectLogStream.onmessage = (message) => {
        try {
            appendRedisMessage(JSON.parse(message.data));
        } catch {
            showToast("Could not read a project chat log entry.", true);
        }
    };
    projectLogStream.onerror = () => {
        if (projectLogStream.readyState === EventSource.CLOSED) {
            showToast("The project chat log stream closed.", true);
        }
    };
}

function setChatRunning(running) {
    chatInput.disabled = running;
    chatSubmit.disabled = running || !chatInput.value.trim();
    chatSubmitLabel.textContent = running ? "Sending…" : "Send";
    chatStatus.classList.toggle("running", running);
    chatStatus.classList.toggle("done", !running);
    chatStatus.lastChild.textContent = running ? " WORKING" : " READY";
}

function updateComposer() {
    const length = chatInput.value.length;
    chatCharCount.textContent = `${length.toLocaleString()} / 5,000`;
    chatSubmit.disabled = chatInput.disabled || !chatInput.value.trim();
}

chatInput.addEventListener("input", updateComposer);
chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const message = chatInput.value.trim();
    if (!message || chatInput.disabled) return;

    chatInput.value = "";
    updateComposer();
    setChatRunning(true);

    try {
        const data = await api(`/api/apps/${encodeURIComponent(projectName)}/chat`, {
            method: "POST",
            body: JSON.stringify({
                message,
                history: [],
            }),
        });
        history.push({ role: "user", content: message });
        history.push({ role: "assistant", content: data.reply });
    } catch (error) {
        appendMessage("assistant", error.message);
        showToast(error.message, true);
    } finally {
        setChatRunning(false);
        chatInput.focus();
    }
});

setChatRunning(false);
loadProjects();
connectProjectLogStream();
