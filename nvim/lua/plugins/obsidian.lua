local vault = vim.fn.expand("~/notes")

return {
  {
    "obsidian-nvim/obsidian.nvim",
    version = "*",
    event = {
      "BufReadPre " .. vault .. "/**.md",
      "BufNewFile " .. vault .. "/**.md",
    },
    cmd = "Obsidian",
    keys = {
      { "<leader>on", "<cmd>Obsidian new<cr>", desc = "New Note" },
      { "<leader>oo", "<cmd>Obsidian quick_switch<cr>", desc = "Open Note" },
      { "<leader>os", "<cmd>Obsidian search<cr>", desc = "Search Notes" },
      { "<leader>od", "<cmd>Obsidian today<cr>", desc = "Today's Note" },
      { "<leader>oy", "<cmd>Obsidian yesterday<cr>", desc = "Yesterday's Note" },
      { "<leader>ot", "<cmd>Obsidian tags<cr>", desc = "Search Tags" },
      { "<leader>ob", "<cmd>Obsidian backlinks<cr>", desc = "Backlinks" },
      { "<leader>ol", "<cmd>Obsidian links<cr>", desc = "Links in Note" },
      { "<leader>oT", "<cmd>Obsidian template<cr>", desc = "Insert Template" },
      { "<leader>op", "<cmd>Obsidian paste_img<cr>", desc = "Paste Image" },
      { "<leader>oO", "<cmd>Obsidian open<cr>", desc = "Open in Obsidian App" },
    },
    ---@module 'obsidian'
    ---@type obsidian.config
    opts = {
      legacy_commands = false,
      workspaces = {
        { name = "notes", path = vault },
      },
      notes_subdir = nil,
      new_notes_location = "current_dir",
      daily_notes = {
        folder = "daily",
        date_format = "%Y-%m-%d",
        template = "daily.md",
      },
      templates = {
        folder = "templates",
      },
      attachments = {
        folder = "attachments",
      },
      picker = {
        name = "snacks.picker",
      },
    },
  },
  {
    "folke/which-key.nvim",
    optional = true,
    opts = {
      spec = {
        { "<leader>o", group = "obsidian", icon = { icon = "󰠮 ", color = "purple" } },
      },
    },
  },
}
