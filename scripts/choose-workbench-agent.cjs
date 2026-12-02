// Exercise the same composer picker used for built-in, native and newly saved profiles.
module.exports = async function chooseAgent(page, id) {
  await page.locator("#rolePicker[data-ready=true]").click();
  await page.locator('#slashList [data-agent-id="' + id + '"]').click();
  await page.waitForFunction(role => document.querySelector("#rolePicker").value === role, id);
};
