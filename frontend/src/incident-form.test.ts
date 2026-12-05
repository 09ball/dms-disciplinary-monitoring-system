import assert from "node:assert/strict";
import test, { mock } from "node:test";

import { JSDOM } from "jsdom";

import { enhanceIncidentForm, type FormDeps } from "./incident-form.js";

const MIB = 1024 * 1024;
const FORM_HTML = `
  <form id="incident-form" data-api-url="/api/incidents" data-max-files="5" data-max-file-bytes="${5 * MIB}"
        data-max-total-bytes="${25 * MIB}" data-allowed-types="image/jpeg,image/png,application/pdf"
        data-allowed-extensions=".jpeg,.jpg,.pdf,.png">
    <input type="hidden" name="csrfmiddlewaretoken" value="tok123">
    <div id="form-errors" hidden></div>
    <input name="student_number" value="HSU-2026-0001">
    <div data-error-for="student_number" hidden></div>
    <div data-error-for="location" hidden></div>
    <input type="file" name="evidence" multiple>
    <div id="evidence-client-errors" hidden></div>
    <button type="submit">Submit</button>
  </form>`;

interface Call {
  readonly url: string;
  readonly init: RequestInit;
}

function setup(
  respond: () => Promise<Response>,
  apiUrl: string | null = "/api/incidents",
  formData?: (form: HTMLFormElement) => FormData,
) {
  const { window } = new JSDOM(FORM_HTML);
  const doc = window.document;
  const form = doc.querySelector<HTMLFormElement>("#incident-form")!;
  if (apiUrl === null) delete form.dataset["apiUrl"];
  const calls: Call[] = [];
  const navigated: string[] = [];
  let postedNormally = 0;
  form.submit = () => {
    postedNormally += 1;
  };
  const deps: FormDeps = {
    fetch: (async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), init: init ?? {} });
      return respond();
    }) as typeof fetch,
    formData: formData ?? ((target) => new window.FormData(target)),
    navigate: (url) => navigated.push(url),
  };
  enhanceIncidentForm(form, deps);

  const button = form.querySelector<HTMLButtonElement>("button")!;
  const slot = (name: string) => form.querySelector<HTMLElement>(`[data-error-for="${name}"]`)!;
  const general = () => form.querySelector<HTMLElement>("#form-errors")!;
  const clientErrors = () => form.querySelector<HTMLElement>("#evidence-client-errors")!;
  const attach = (...files: { name: string; size: number; type: string }[]) => {
    const input = form.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: files, configurable: true });
    input.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  const send = async () => {
    const event = new window.Event("submit", { bubbles: true, cancelable: true });
    form.dispatchEvent(event);
    await new Promise((resolve) => setTimeout(resolve, 0));
    return event;
  };
  return { form, button, calls, navigated, slot, general, clientErrors, attach, send, postedNormally: () => postedNormally };
}

const json = (status: number, body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status }));
const jpeg = (name = "a.jpg", size = 1000) => ({ name, size, type: "image/jpeg" });

test("a created report is sent to the JSON API with the CSRF token and the browser then opens it", async () => {
  const ui = setup(() => json(201, { incident_id: 9, status: "UNDER_REVIEW", detail_url: "/reporter/incidents/9/" }));

  const event = await ui.send();

  assert.equal(event.defaultPrevented, true);
  assert.equal(ui.calls.length, 1);
  assert.equal(ui.calls[0]!.url, "/api/incidents");
  assert.equal(ui.calls[0]!.init.method, "POST");
  assert.deepEqual(ui.calls[0]!.init.headers, { "X-CSRFToken": "tok123", Accept: "application/json" });
  assert.equal(ui.calls[0]!.init.credentials, "same-origin");
  assert.deepEqual(ui.navigated, ["/reporter/incidents/9/"]);
});

test("field errors from the server appear beside their fields and the form can be sent again", async () => {
  const ui = setup(() =>
    json(400, { errors: { student_number: ["No enrolled student found with that number."], location: ["This field is required."] } }),
  );

  await ui.send();

  assert.equal(ui.slot("student_number").hidden, false);
  assert.equal(ui.slot("student_number").textContent, "No enrolled student found with that number.");
  assert.equal(ui.slot("location").textContent, "This field is required.");
  assert.equal(ui.button.disabled, false);
  assert.deepEqual(ui.navigated, []);
});

test("an error for a field with no slot is shown in the general area instead of vanishing", async () => {
  const ui = setup(() => json(400, { errors: { evidence: ["bad file"], __all__: ["something general"] } }));

  await ui.send();

  assert.equal(ui.general().hidden, false);
  assert.match(ui.general().textContent ?? "", /bad file/);
  assert.match(ui.general().textContent ?? "", /something general/);
});

test("server messages are shown as text, never interpreted as HTML", async () => {
  const ui = setup(() => json(400, { errors: { location: ['<img src=x onerror="alert(1)">'] } }));

  await ui.send();

  assert.equal(ui.slot("location").querySelector("img"), null);
  assert.equal(ui.slot("location").textContent, '<img src=x onerror="alert(1)">');
});

test("a new attempt clears the previous errors first", async () => {
  let attempt = 0;
  const ui = setup(() => (attempt++ === 0 ? json(400, { errors: { location: ["Nope."] } }) : json(201, { detail_url: "/r/1/" })));

  await ui.send();
  assert.equal(ui.slot("location").hidden, false);
  await ui.send();

  assert.equal(ui.slot("location").hidden, true);
  assert.deepEqual(ui.navigated, ["/r/1/"]);
});

test("the submit button is disabled while the request is in flight", async () => {
  let release!: (response: Response) => void;
  const ui = setup(() => new Promise<Response>((resolve) => (release = resolve)));

  const sending = ui.send();
  assert.equal(ui.button.disabled, true);
  release(new Response(JSON.stringify({ errors: {} }), { status: 400 }));
  await sending;
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(ui.button.disabled, false);
});

test("an evidence selection that breaks the limits stops the submit before any request", async () => {
  const ui = setup(() => json(201, { detail_url: "/r/1/" }));
  ui.attach(...Array.from({ length: 6 }, (_, i) => jpeg(`f${i}.jpg`)));

  await ui.send();

  assert.equal(ui.calls.length, 0);
  assert.equal(ui.clientErrors().hidden, false);
  assert.match(ui.clientErrors().textContent ?? "", /at most 5 files/);
});

test("choosing files shows problems straight away, and fixing the selection clears them", async () => {
  const ui = setup(() => json(201, { detail_url: "/r/1/" }));

  ui.attach({ name: "evil.exe", size: 10, type: "application/x-msdownload" });
  assert.match(ui.clientErrors().textContent ?? "", /must be a JPEG, PNG or PDF/);
  ui.attach(jpeg());

  assert.equal(ui.clientErrors().hidden, true);
});

test("a lost connection after the request was sent never resends the report", async () => {
  const logged = mock.method(console, "error", () => {});
  const ui = setup(() => Promise.reject(new TypeError("connection dropped")));

  await ui.send();

  assert.equal(ui.calls.length, 1);
  assert.equal(ui.postedNormally(), 0);
  assert.match(ui.general().textContent ?? "", /cannot tell whether the report was submitted/);
  assert.match(ui.general().textContent ?? "", /Check My reports/);
  assert.equal(ui.button.disabled, false);
  assert.equal(logged.mock.callCount(), 1);
  logged.mock.restore();
});

test("if the request cannot even be built nothing was sent, so the form is posted normally", async () => {
  const logged = mock.method(console, "error", () => {});
  const ui = setup(
    () => json(201, { detail_url: "/r/1/" }),
    "/api/incidents",
    () => {
      throw new TypeError("FormData is not available");
    },
  );

  await ui.send();

  assert.equal(ui.calls.length, 0);
  assert.equal(ui.postedNormally(), 1);
  assert.equal(logged.mock.callCount(), 1);
  logged.mock.restore();
});

test("session, size and unexpected failures each give a plain message", async () => {
  for (const [status, expected] of [
    [403, /Sign in again/],
    [401, /Sign in again/],
    [413, /too large/],
    [500, /Try again/],
  ] as const) {
    const ui = setup(() => json(status, {}));
    await ui.send();
    assert.match(ui.general().textContent ?? "", expected, `status ${status}`);
    assert.equal(ui.button.disabled, false);
  }
});

test("without a JSON endpoint configured the browser posts the form itself", async () => {
  const ui = setup(() => json(201, { detail_url: "/r/1/" }), null);

  const event = await ui.send();

  assert.equal(event.defaultPrevented, false);
  assert.equal(ui.calls.length, 0);
});
