"use strict";
const $ = (selector) => document.querySelector(selector);
function node(tag, text = "", style = "") {
  const item = document.createElement(tag);
  item.className = style;
  item.textContent = text;
  return item;
}
function themeLabel() {
  $("#theme").textContent = theme.dataset.theme === "dark" ? "浅色模式" : "深色模式";
}
themeLabel();
$("#theme").onclick = () => {
  theme.dataset.theme = theme.dataset.theme === "dark" ? "light" : "dark";
  localStorage.setItem("theme", theme.dataset.theme);
  themeLabel();
};
$("#exit").onclick = () => location.reload();
