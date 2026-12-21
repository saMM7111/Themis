import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

test("import, ask, follow a citation, and export a developer guide", async ({ page }) => {
  test.skip(!process.env.THEMIS_E2E_BASE_URL, "Use a disposable Themis stack with signup enabled");
  const repository = "samm7111/themis";
  const path = "apps/web/app/workspace/repository-forms.tsx";
  const question = "Where is ImportRepositoryForm defined?";

  await page.goto("/?mode=register");
  await page.getByLabel("Email", { exact: true }).fill(`browser-${randomUUID()}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(randomUUID());
  await page.getByRole("button", { name: "Create account", exact: true }).click();
  await expect(page).toHaveURL(/\/workspace$/);

  await page.getByLabel("GitHub repository", { exact: true }).fill(repository);
  await page.getByRole("button", { name: "Import repository", exact: true }).click();
  await expect(page.getByRole("heading", { name: repository, exact: true })).toBeVisible();
  const browse = page.getByRole("link", { name: "Browse source", exact: true });
  await expect(browse).toBeVisible({ timeout: 65_000 });
  await browse.click();
  const commitField = page.getByRole("region", { name: "Snapshot overview" }).locator("code").first();
  await expect(commitField).toHaveText(/^[a-f0-9]{40}$/);
  const commit = await commitField.innerText();

  await page.getByRole("link", { name: "Ask about this snapshot", exact: true }).click();
  await page.getByRole("textbox", { name: "Ask about the repository", exact: true }).fill(question);
  await page.getByRole("button", { name: "Ask question", exact: true }).click();
  await expect(page.getByRole("heading", { name: question, exact: true })).toBeVisible();
  const citation = page.getByRole("link", { name: /^apps\/web\/app\/workspace\/repository-forms\.tsx:\d+–\d+$/ });
  await expect(citation).toBeVisible();
  await citation.click();
  await expect(page.getByRole("heading", { name: path, exact: true })).toBeVisible();
  await expect(page.getByText("export function ImportRepositoryForm", { exact: false })).toBeVisible();

  await page.getByRole("link", { name: "Generate documentation", exact: true }).click();
  await page.getByRole("combobox", { name: "Guide audience", exact: true }).selectOption("developer");
  await page.getByRole("button", { name: "Generate guide", exact: true }).click();
  const exportLink = page.getByRole("link", { name: "Download Markdown", exact: true });
  await expect(exportLink).toBeVisible({ timeout: 35_000 });
  const downloadEvent = page.waitForEvent("download");
  await exportLink.click();
  const download = await downloadEvent;
  const markdown = await readFile(await download.path(), "utf-8");
  expect(markdown).toContain(`# Developer guide for ${repository}`);
  expect(markdown).toContain(`Commit: ${commit}`);
  expect(markdown).toContain(`https://github.com/${repository}/blob/${commit}/`);
});
