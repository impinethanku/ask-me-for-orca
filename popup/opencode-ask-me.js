// Ask Me for OpenCode 2: shows OpenCode's questions in a popup and gives the answer back.
// Added and removed by the Ask Me panel in Orca. https://github.com/impinethanku/ask-me-for-orca
import { spawn } from "node:child_process";

const PYTHON = "__PYTHON__", APP = "__APP__";

/** Runs the popup. Resolves with what it printed; never rejects, so OpenCode goes on without it. */
function popup(mode, input) {
  return new Promise((resolve) => {
    const child = spawn(PYTHON, [`${APP}/ask_popup.py`, mode], { windowsHide: true, stdio: ["pipe", "pipe", "ignore"] });
    let out = "";
    child.stdout.setEncoding("utf8").on("data", (text) => (out += text));
    child.on("error", () => resolve(""));
    child.on("close", () => resolve(out));
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(input));
  });
}

const questionsOf = (form) => (form.fields ?? []).map((field) => ({
  question: field.description || field.title || form.title,
  header: field.description ? field.title || "" : "",
  multiSelect: field.type === "multiselect",
  options: (field.options ?? []).map((o) => ({ label: o.label || o.value, description: o.description || "" })),
}));

/** The popup's texts as the form wants them: option values, or the typed words. */
function answerOf(form, answers) {
  const answer = {};
  form.fields.forEach((field, i) => {
    const values = (answers[i] ?? []).map((text) => field.options?.find((o) => (o.label || o.value) === text)?.value ?? text);
    if (values.length) answer[field.key] = field.type === "multiselect" ? values : values.join(", ");
  });
  return answer;
}

async function setup(ctx) {
  if (process.platform !== "win32" || typeof ctx?.event?.subscribe !== "function") return;
  // One server can serve several terminals; its environment names only the chat or terminal tab that started it.
  const own = !process.argv.includes("serve") || process.argv.includes("--stdio");
  const chat = own ? process.env.ORCA_AGENT_SESSION_ID ?? "" : "";
  const tab = own ? process.env.ORCA_TAB_ID ?? "" : "";
  // Where "Answer in the app" goes without a chat id; with one, the handle isn't the chat's own place.
  const terminal = own && !chat ? process.env.ORCA_TERMINAL_HANDLE ?? "" : "";
  const open = new Set(), seen = new Set(), stop = new AbortController();
  const id = (form) => `opencode-${form}`.replace(/[^\w-]/g, "-").slice(0, 128);

  async function ask(form, cwd) {
    open.add(form.id);
    const reply = typeof ctx.session?.form?.reply === "function"; // Since OpenCode 2.5.
    const out = await popup("ask", { session_id: id(form.id), agent: "OpenCode", chat, tab, terminal, cwd, reply, questions: questionsOf(form) });
    if (!open.delete(form.id) || !out) return;
    try {
      await ctx.session.form.reply({ sessionID: form.sessionID, formID: form.id, answer: answerOf(form, JSON.parse(out).answers) });
    } catch (error) {
      if (error?._tag !== "FormAlreadySettledError") throw error; // Answered in the chat a moment earlier.
    }
  }

  (async () => {
    for await (const event of ctx.event.subscribe({ signal: stop.signal })) {
      const { type, data } = event;
      if (type === "form.created" && data?.form?.metadata?.kind === "question") {
        if (seen.has(data.form.id)) continue;
        seen.add(data.form.id);
        ask(data.form, event.location?.directory ?? ctx.location?.directory ?? "").catch((error) => console.warn("[ask-me]", error?.message));
      } else if ((type === "form.replied" || type === "form.cancelled") && data?.id) {
        seen.add(data.id);
        if (open.delete(data.id)) void popup("close", { session_id: id(data.id) }); // Answered or dropped in the chat.
      }
    }
  })().catch((error) => { if (!stop.signal.aborted) console.warn("[ask-me]", error?.message); });

  return () => {
    stop.abort();
    for (const form of open) void popup("close", { session_id: id(form) });
    open.clear();
  };
}

export default { id: "ask-me", setup };
