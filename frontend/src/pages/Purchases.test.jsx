// @vitest-environment jsdom
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setToken } from "../api/client.js";
import { USERS, apiError, callsTo, json, page, renderApp, resetBrowserState, signedInAs } from "../test-utils.jsx";
import { CODE_MESSAGES, RECEIPT_MAX_BYTES } from "./Purchases.jsx";

beforeEach(() => {
  setToken(null);
  resetBrowserState();
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

// Synthetic rows shaped like the Purchase / Receipt bodies in api_contracts.md.
const DRAFT = {
  id: 1,
  supplier_id: 3,
  reference_no: "PO-TEST-001",
  status: "draft",
  total_amount: "250.5",
  ordered_on: null,
  received_at: null,
  received_by: null,
  items: [
    { item_id: 7, quantity: 10, unit_price: "20.00" },
    { item_id: 8, quantity: 1, unit_price: "50.5" },
  ],
  created_by: 2,
  created_at: "2026-11-20T00:00:00Z",
  updated_at: "2026-11-20T00:00:00Z",
};
const ORDERED = { ...DRAFT, id: 2, reference_no: "PO-TEST-002", status: "ordered", ordered_on: "2026-11-21" };
const RECEIVED = { ...ORDERED, id: 3, reference_no: "PO-TEST-003", status: "received", received_by: 2 };
const CANCELLED = { ...DRAFT, id: 4, reference_no: "PO-TEST-004", status: "cancelled" };
const HASH_A = "a".repeat(64);
const HASH_B = "b".repeat(64);
const RECEIPT = {
  id: 9,
  purchase_id: 1,
  original_filename: "receipt.pdf",
  content_type: "application/pdf",
  size_bytes: 2048,
  sha256: HASH_A,
  uploaded_by: 2,
  uploaded_at: "2026-11-22T00:00:00Z",
};

const baseRoutes = () => ({ "GET /api/purchases": () => json(200, page([DRAFT, ORDERED, RECEIVED, CANCELLED])) });

async function openPurchases(account = USERS.warehouse, routes = {}) {
  signedInAs(account, { ...baseRoutes(), ...routes });
  renderApp("/purchases");
  await screen.findByRole("cell", { name: "PO-TEST-001" });
}
const row = (id) => screen.getByRole("cell", { name: `#${id}` }).closest("tr");
const pdf = (name = "receipt.pdf", type = "application/pdf") => new File(["%PDF-1.4 synthetic"], name, { type });

describe("purchases page: list", () => {
  it.each(["admin", "warehouse", "auditor"])("shows the purchases to %s with paging parameters", async (role) => {
    await openPurchases(USERS[role]);
    expect(callsTo("GET /api/purchases")[0][0]).toBe("/api/purchases?page=1&page_size=20");
    expect(screen.getByText(/Page 1 of 1 \(4 purchases\)/)).toBeTruthy();
    expect(within(row(1)).getByText("250.50 PKR")).toBeTruthy();
    expect(within(row(1)).getByText("item 7: 10 × 20.00")).toBeTruthy();
    expect(within(row(1)).getByText("item 8: 1 × 50.50")).toBeTruthy();
    expect(within(row(3)).getByText("received")).toBeTruthy();
  });

  it("field has no view_purchases: the route shows Forbidden and calls no purchase API", async () => {
    signedInAs(USERS.field, baseRoutes());
    renderApp("/purchases");
    expect(await screen.findByText("403 - Forbidden")).toBeTruthy();
    expect(callsTo("GET /api/purchases")).toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Purchases" })).toBeNull();
  });

  it("a 403 from the server shows the Forbidden page", async () => {
    signedInAs(USERS.auditor, { "GET /api/purchases": () => apiError(403, "FORBIDDEN", "Not allowed") });
    renderApp("/purchases");
    expect(await screen.findByText("403 - Forbidden")).toBeTruthy();
  });

  it("shows a server error on the list", async () => {
    signedInAs(USERS.admin, { "GET /api/purchases": () => apiError(500, "INTERNAL_ERROR", "Database unavailable") });
    renderApp("/purchases");
    expect(await screen.findByText("Database unavailable")).toBeTruthy();
  });

  it("is in the menu for roles with view_purchases", async () => {
    await openPurchases(USERS.auditor);
    expect(screen.getByRole("link", { name: "Purchases" }).getAttribute("href")).toBe("/purchases");
  });
});

describe("purchases page: read-only roles", () => {
  it.each(["admin", "auditor"])("%s sees no create, order, receive, cancel or attach controls", async (role) => {
    await openPurchases(USERS[role]);
    expect(screen.queryByRole("heading", { name: "Create draft purchase" })).toBeNull();
    for (const name of [/^Order purchase/, /^Receive purchase/, /^Cancel purchase/, /^Attach receipt/]) {
      expect(screen.queryByRole("button", { name })).toBeNull();
    }
    expect(screen.queryByRole("columnheader", { name: "Actions" })).toBeNull();
    // verify_receipt_hash: they may still verify a receipt by id
    expect(screen.getByRole("heading", { name: "Verify a receipt by ID" })).toBeTruthy();
  });

  it("warehouse sees each action only where the status allows it", async () => {
    await openPurchases();
    expect(within(row(1)).getByRole("button", { name: "Order purchase #1" })).toBeTruthy();
    expect(within(row(1)).queryByRole("button", { name: /Receive/ })).toBeNull();
    expect(within(row(2)).getByRole("button", { name: "Receive purchase #2" })).toBeTruthy();
    expect(within(row(2)).getByRole("button", { name: "Cancel purchase #2" })).toBeTruthy();
    expect(within(row(3)).queryByRole("button", { name: /Cancel|Order|Receive/ })).toBeNull();
    expect(within(row(3)).getByRole("button", { name: "Attach receipt to purchase #3" })).toBeTruthy();
    expect(within(row(4)).queryByRole("button", { name: /Cancel|Order|Receive|Attach/ })).toBeNull(); // only "Show receipts"
  });
});

describe("purchases page: create draft", () => {
  it("sends the lines with the price as a string and shows the server total", async () => {
    const user = userEvent.setup();
    const created = { ...DRAFT, id: 5, reference_no: "PO-NEW", total_amount: "75.00" };
    await openPurchases(USERS.warehouse, { "POST /api/purchases": () => json(201, created) });

    await user.type(screen.getByLabelText("Supplier ID"), "3");
    await user.type(screen.getByLabelText("Reference number"), "PO-NEW");
    await user.type(screen.getByLabelText("Item ID", { selector: "#line-item-0" }), "7");
    await user.type(screen.getByLabelText("Quantity", { selector: "#line-qty-0" }), "2");
    await user.type(screen.getByLabelText("Unit price (PKR)", { selector: "#line-price-0" }), "25.00");
    await user.click(screen.getByRole("button", { name: "Add line" }));
    await user.type(screen.getByLabelText("Item ID", { selector: "#line-item-1" }), "8");
    await user.type(screen.getByLabelText("Quantity", { selector: "#line-qty-1" }), "1");
    await user.type(screen.getByLabelText("Unit price (PKR)", { selector: "#line-price-1" }), "25");
    await user.click(screen.getByRole("button", { name: "Create draft" }));

    expect(await screen.findByText(/Draft purchase PO-NEW \(#5\) created, total 75.00 PKR/)).toBeTruthy();
    expect(JSON.parse(callsTo("POST /api/purchases")[0][1].body)).toEqual({
      supplier_id: 3,
      reference_no: "PO-NEW",
      items: [
        { item_id: 7, quantity: 2, unit_price: "25.00" },
        { item_id: 8, quantity: 1, unit_price: "25" },
      ],
    });
    await waitFor(() => expect(callsTo("GET /api/purchases")).toHaveLength(2)); // list reloaded
  });

  it("can remove a line but never the last one", async () => {
    const user = userEvent.setup();
    await openPurchases();
    expect(screen.getByRole("button", { name: "Remove line 1" }).disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Add line" }));
    expect(screen.getByRole("group", { name: "Line 2" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Remove line 2" }));
    expect(screen.queryByRole("group", { name: "Line 2" })).toBeNull();
  });

  it("shows the server's error message", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases": () => apiError(409, "DUPLICATE", "reference_no already exists"),
    });
    await user.type(screen.getByLabelText("Supplier ID"), "3");
    await user.type(screen.getByLabelText("Reference number"), "PO-TEST-001");
    await user.type(screen.getByLabelText("Item ID", { selector: "#line-item-0" }), "7");
    await user.type(screen.getByLabelText("Quantity", { selector: "#line-qty-0" }), "1");
    await user.type(screen.getByLabelText("Unit price (PKR)", { selector: "#line-price-0" }), "1.00");
    await user.click(screen.getByRole("button", { name: "Create draft" }));
    expect(await screen.findByText("reference_no already exists")).toBeTruthy();
    expect(screen.getByText(CODE_MESSAGES.DUPLICATE)).toBeTruthy();
  });
});

describe("purchases page: order, cancel, receive", () => {
  it("orders a draft and updates the row", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/1/order": () => json(200, { ...DRAFT, status: "ordered", ordered_on: "2026-12-05" }),
    });
    await user.click(screen.getByRole("button", { name: "Order purchase #1" }));
    expect(await screen.findByText("Purchase PO-TEST-001 (#1) is now ordered.")).toBeTruthy();
    expect(within(row(1)).getByText("ordered")).toBeTruthy();
    expect(callsTo("POST /api/purchases/1/order")[0][1].body).toBeUndefined();
  });

  it("cancels only with a reason", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/2/cancel": () => json(200, { ...ORDERED, status: "cancelled" }),
    });
    await user.click(screen.getByRole("button", { name: "Cancel purchase #2" }));
    const confirm = screen.getByRole("button", { name: "Confirm cancel" });
    expect(confirm.disabled).toBe(true);
    await user.type(screen.getByLabelText("Reason"), "supplier out of stock");
    await user.click(confirm);
    expect(await screen.findByText("Purchase PO-TEST-002 (#2) is now cancelled.")).toBeTruthy();
    expect(JSON.parse(callsTo("POST /api/purchases/2/cancel")[0][1].body)).toEqual({ reason: "supplier out of stock" });
  });

  it("receives an ordered purchase (warehouse)", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/2/receive": () => json(200, { ...ORDERED, status: "received" }),
    });
    await user.click(screen.getByRole("button", { name: "Receive purchase #2" }));
    expect(await screen.findByText("Purchase PO-TEST-002 (#2) is now received.")).toBeTruthy();
  });

  it("explains PURCHASE_NOT_RECEIVABLE", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/2/receive": () => apiError(409, "PURCHASE_NOT_RECEIVABLE", "Purchase is not ordered"),
    });
    await user.click(screen.getByRole("button", { name: "Receive purchase #2" }));
    expect(await screen.findByText("Purchase is not ordered")).toBeTruthy();
    expect(screen.getByText(CODE_MESSAGES.PURCHASE_NOT_RECEIVABLE)).toBeTruthy();
  });

  it("explains STOCK_TOO_LOW if the server answers it", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/2/receive": () => apiError(409, "STOCK_TOO_LOW", "Insufficient stock"),
    });
    await user.click(screen.getByRole("button", { name: "Receive purchase #2" }));
    expect(await screen.findByText(CODE_MESSAGES.STOCK_TOO_LOW)).toBeTruthy();
  });

  it("shows a server 403 on an action as an error, not a crash", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/1/order": () => apiError(403, "FORBIDDEN", "Missing capability manage_procurement"),
    });
    await user.click(screen.getByRole("button", { name: "Order purchase #1" }));
    expect(await screen.findByText("Missing capability manage_procurement")).toBeTruthy();
    expect(screen.getByText("Your role does not allow this action.")).toBeTruthy();
  });
});

describe("purchases page: receipt upload", () => {
  async function openUpload(routes = {}, options) {
    const user = userEvent.setup(options);
    await openPurchases(USERS.warehouse, routes);
    await user.click(screen.getByRole("button", { name: "Attach receipt to purchase #1" }));
    const form = screen.getByRole("form", { name: "Upload receipt for purchase #1" });
    return { user, form, input: within(form).getByLabelText(/Receipt file/) };
  }

  it("uploads the file as FormData (field 'file') and lists the receipt with its hash", async () => {
    const { user, form, input } = await openUpload({ "POST /api/purchases/1/receipts": () => json(201, RECEIPT) });
    const file = pdf();
    await user.upload(input, file);
    await user.click(within(form).getByRole("button", { name: "Upload" }));

    expect(await screen.findByText("Receipt #9 attached to purchase #1.")).toBeTruthy();
    const options = callsTo("POST /api/purchases/1/receipts")[0][1];
    expect(options.body).toBeInstanceOf(FormData);
    expect(options.body.get("file")).toBe(file);
    expect(options.headers["Content-Type"]).toBeUndefined();
    const receiptRow = screen.getByRole("cell", { name: "R9" }).closest("tr");
    expect(within(receiptRow).getByText(HASH_A)).toBeTruthy();
    expect(within(receiptRow).getByText("receipt.pdf")).toBeTruthy();
    expect(within(receiptRow).getByText("2 KB")).toBeTruthy();
  });

  it.each([
    ["image/png", "scan.png"],
    ["image/jpeg", "scan.jpg"],
  ])("accepts %s", async (type, name) => {
    const { user, form, input } = await openUpload({
      "POST /api/purchases/1/receipts": () => json(201, { ...RECEIPT, original_filename: name, content_type: type }),
    });
    await user.upload(input, pdf(name, type));
    await user.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Receipt #9 attached to purchase #1.")).toBeTruthy();
  });

  it("refuses a file over 5 MB in the browser and sends nothing", async () => {
    const { user, form, input } = await openUpload();
    const big = pdf();
    Object.defineProperty(big, "size", { value: RECEIPT_MAX_BYTES + 1 });
    await user.upload(input, big);
    await user.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText(CODE_MESSAGES.FILE_TOO_LARGE)).toBeTruthy();
    expect(callsTo("POST /api/purchases/1/receipts")).toHaveLength(0);
  });

  it("accepts exactly 5 MB in the browser (the server re-checks)", async () => {
    const { user, form, input } = await openUpload({ "POST /api/purchases/1/receipts": () => json(201, RECEIPT) });
    const edge = pdf();
    Object.defineProperty(edge, "size", { value: RECEIPT_MAX_BYTES });
    await user.upload(input, edge);
    await user.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Receipt #9 attached to purchase #1.")).toBeTruthy();
  });

  it("refuses a file type other than PDF, PNG or JPEG in the browser and sends nothing", async () => {
    const { user, form, input } = await openUpload({}, { applyAccept: false });
    await user.upload(input, new File(["hello"], "notes.txt", { type: "text/plain" }));
    await user.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText(CODE_MESSAGES.FILE_TYPE_NOT_ALLOWED)).toBeTruthy();
    expect(callsTo("POST /api/purchases/1/receipts")).toHaveLength(0);
  });

  it.each([
    [413, "FILE_TOO_LARGE", "File exceeds 5 MB"],
    [415, "FILE_TYPE_NOT_ALLOWED", "Only PDF, PNG or JPEG"],
    [400, "FILE_CONTENT_MISMATCH", "File content does not match its type"],
    [400, "EMPTY_FILE", "File is empty"],
    [409, "INVALID_STATE", "Purchase is cancelled"],
  ])("shows the server's %s %s with a clear message", async (status, code, message) => {
    const { user, form, input } = await openUpload({
      "POST /api/purchases/1/receipts": () => apiError(status, code, message),
    });
    await user.upload(input, pdf());
    await user.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await within(form).findByText(message)).toBeTruthy();
    expect(within(form).getByText(CODE_MESSAGES[code])).toBeTruthy();
    expect(within(form).getByText(new RegExp(`code: ${code}`))).toBeTruthy();
  });
});

describe("purchases page: receipt verification", () => {
  const verifyOk = { receipt_id: 9, valid: true, stored_sha256: HASH_A, computed_sha256: HASH_A, reason: null };
  const verifyBad = { receipt_id: 9, valid: false, stored_sha256: HASH_A, computed_sha256: HASH_B, reason: "HASH_MISMATCH" };

  async function uploadThenVerify(verifyResponse) {
    const user = userEvent.setup();
    await openPurchases(USERS.warehouse, {
      "POST /api/purchases/1/receipts": () => json(201, RECEIPT),
      "GET /api/receipts/9/verify": verifyResponse,
    });
    await user.click(screen.getByRole("button", { name: "Attach receipt to purchase #1" }));
    await user.upload(screen.getByLabelText(/Receipt file/), pdf());
    await user.click(screen.getByRole("button", { name: "Upload" }));
    await user.click(await screen.findByRole("button", { name: "Verify receipt #9" }));
    return screen.findByRole("status", { name: "Receipt #9 verification" });
  }

  it("shows Valid with both hashes", async () => {
    const result = await uploadThenVerify(() => json(200, verifyOk));
    expect(within(result).getByText("Valid")).toBeTruthy();
    expect(within(result).getAllByText(HASH_A)).toHaveLength(2);
  });

  it("shows TAMPERED with the stored and the computed hash", async () => {
    const result = await uploadThenVerify(() => json(200, verifyBad));
    expect(within(result).getByText("TAMPERED")).toBeTruthy();
    expect(within(result).getByText(HASH_A)).toBeTruthy();
    expect(within(result).getByText(HASH_B)).toBeTruthy();
    expect(within(result).getByText(/no longer matches the hash/)).toBeTruthy();
  });

  it("shows TAMPERED when the stored file is missing", async () => {
    const result = await uploadThenVerify(() =>
      json(200, { ...verifyBad, computed_sha256: null, reason: "FILE_MISSING" })
    );
    expect(within(result).getByText("TAMPERED")).toBeTruthy();
    expect(within(result).getByText("(none: file missing)")).toBeTruthy();
  });

  it.each(["admin", "auditor"])("%s verifies a receipt by id", async (role) => {
    const user = userEvent.setup();
    await openPurchases(USERS[role], { "GET /api/receipts/9/verify": () => json(200, verifyBad) });
    await user.type(screen.getByLabelText("Receipt ID"), "9");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    await user.click(await screen.findByRole("button", { name: "Verify receipt #9" }));
    const result = await screen.findByRole("status", { name: "Receipt #9 verification" });
    expect(within(result).getByText("TAMPERED")).toBeTruthy();
    expect(callsTo("GET /api/receipts/9/verify")[0][1].headers.Authorization).toBe("Bearer tok");
  });

  it("shows the server's error for an unknown receipt", async () => {
    const user = userEvent.setup();
    await openPurchases(USERS.auditor, { "GET /api/receipts/77/verify": () => apiError(404, "NOT_FOUND", "Receipt not found") });
    await user.type(screen.getByLabelText("Receipt ID"), "77");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    await user.click(await screen.findByRole("button", { name: "Verify receipt #77" }));
    expect(await screen.findByText("Receipt not found")).toBeTruthy();
  });
});
