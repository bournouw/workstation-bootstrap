-- Keymaps are automatically loaded on the VeryLazy event
-- Default keymaps that are always set: https://github.com/LazyVim/LazyVim/blob/main/lua/lazyvim/config/keymaps.lua
-- Add any additional keymaps here

-- Move between windows with Alt + Left/Right
vim.keymap.set("n", "<M-Left>", "<C-w>h", { desc = "Go to Left Window", remap = true })
vim.keymap.set("n", "<M-Right>", "<C-w>l", { desc = "Go to Right Window", remap = true })
vim.keymap.set("t", "<M-Left>", "<cmd>wincmd h<cr>", { desc = "Go to Left Window" })
vim.keymap.set("t", "<M-Right>", "<cmd>wincmd l<cr>", { desc = "Go to Right Window" })
