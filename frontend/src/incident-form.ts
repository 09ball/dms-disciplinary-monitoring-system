import { validateEvidenceSelection, type EvidenceLimits } from "./evidence-rules.js";

export interface FormDeps {
  readonly fetch: typeof fetch;
  readonly formData: (form: HTMLFormElement) => FormData;
  readonly navigate: (url: string) => void;
}

interface CreatedBody {
  readonly detail_url: string;
}

interface ErrorBody {
  readonly errors: Readonly<Record<string, readonly string[]>>;
}

function isCreated(value: unknown): value is CreatedBody {
  return typeof value === "object" && value !== null && typeof (value as CreatedBody).detail_url === "string";
}

function isErrorBody(value: unknown): value is ErrorBody {
  return typeof value === "object" && value !== null && typeof (value as ErrorBody).errors === "object";
}

function readLimits(form: HTMLFormElement): EvidenceLimits {
  const data = form.dataset;
  return {
    maxFiles: Number(data["maxFiles"]),
    maxFileBytes: Number(data["maxFileBytes"]),
    maxTotalBytes: Number(data["maxTotalBytes"]),
    allowedTypes: (data["allowedTypes"] ?? "").split(",").filter(Boolean),
    allowedExtensions: (data["allowedExtensions"] ?? "").split(",").filter(Boolean),
  };
}

function showMessages(target: HTMLElement | null, messages: readonly string[]): void {
  if (!target) return;
  const doc = target.ownerDocument;
  target.replaceChildren(
    ...messages.map((message) => {
      const line = doc.createElement("div");
      line.textContent = message;
      return line;
    }),
  );
  target.hidden = messages.length === 0;
}

function errorSlot(form: HTMLFormElement, field: string): HTMLElement | null {
  for (const slot of form.querySelectorAll<HTMLElement>("[data-error-for]")) {
    if (slot.dataset["errorFor"] === field) return slot;
  }
  return null;
}

function clearServerErrors(form: HTMLFormElement): void {
  for (const slot of form.querySelectorAll<HTMLElement>("[data-error-for]")) {
    showMessages(slot, []);
  }
  showMessages(form.querySelector<HTMLElement>("#form-errors"), []);
}

function showServerErrors(form: HTMLFormElement, errors: Readonly<Record<string, readonly string[]>>): void {
  const general = form.querySelector<HTMLElement>("#form-errors");
  const leftover: string[] = [];
  for (const [field, messages] of Object.entries(errors)) {
    const slot = field === "__all__" ? null : errorSlot(form, field);
    if (slot) showMessages(slot, messages);
    else leftover.push(...messages);
  }
  if (leftover.length > 0) showMessages(general, leftover);
}

export function enhanceIncidentForm(form: HTMLFormElement, deps: FormDeps): void {
  const fileInput = form.querySelector<HTMLInputElement>('input[type="file"]');
  const clientErrors = form.querySelector<HTMLElement>("#evidence-client-errors");
  const general = form.querySelector<HTMLElement>("#form-errors");
  const submit = form.querySelector<HTMLButtonElement>('button[type="submit"]');
  const apiUrl = form.dataset["apiUrl"];
  const limits = readLimits(form);

  const checkEvidence = (): string[] => {
    const files = Array.from(fileInput?.files ?? [], (f) => ({ name: f.name, size: f.size, type: f.type }));
    const problems = validateEvidenceSelection(files, limits);
    showMessages(clientErrors, problems);
    return problems;
  };

  fileInput?.addEventListener("change", checkEvidence);

  form.addEventListener("submit", async (event) => {
    if (!apiUrl) return;
    event.preventDefault();
    clearServerErrors(form);
    if (checkEvidence().length > 0) return;

    const csrf = form.querySelector<HTMLInputElement>('input[name="csrfmiddlewaretoken"]')?.value ?? "";
    if (submit) submit.disabled = true;

    let pending: Promise<Response>;
    try {
      pending = deps.fetch(apiUrl, {
        method: "POST",
        body: deps.formData(form),
        headers: { "X-CSRFToken": csrf, Accept: "application/json" },
        credentials: "same-origin",
      });
    } catch (error) {
      console.error("Enhanced submit could not start; posting the form normally.", error);
      form.submit();
      return;
    }

    try {
      const response = await pending;
      const body: unknown = await response.json().catch(() => null);
      if (response.status === 201 && isCreated(body)) {
        deps.navigate(body.detail_url);
        return;
      }
      if (response.status === 400 && isErrorBody(body)) {
        showServerErrors(form, body.errors);
      } else if (response.status === 413) {
        showMessages(general, ["The upload is too large."]);
      } else if (response.status === 401 || response.status === 403) {
        showMessages(general, ["Your session has expired or you are not allowed to do this. Sign in again."]);
      } else {
        showMessages(general, ["The report could not be submitted. Try again."]);
      }
    } catch (error) {
      console.error("No answer to the report submission.", error);
      showMessages(general, [
        "The connection was lost, so we cannot tell whether the report was submitted. Check My reports before sending it again.",
      ]);
    }
    if (submit) submit.disabled = false;
  });
}

if (typeof document !== "undefined") {
  const form = document.querySelector<HTMLFormElement>("#incident-form");
  if (form) {
    enhanceIncidentForm(form, {
      fetch: (input, init) => window.fetch(input, init),
      formData: (target) => new FormData(target),
      navigate: (url) => window.location.assign(url),
    });
  }
}
