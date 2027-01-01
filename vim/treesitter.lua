-- rw in nvim-treesitter (its `main` branch, for Neovim 0.12). Put this before the plugin is
-- used, then run `:TSInstall rw`. Without the plugin, see editors/tree-sitter-rw/README.md.

vim.filetype.add({ extension = { rw = "rw" } })

vim.api.nvim_create_autocmd("User", {
  pattern = "TSUpdate",
  callback = function()
    require("nvim-treesitter.parsers").rw = {
      install_info = {
        url = "https://github.com/rwlang-org/rw",
        branch = "main",
        location = "editors/tree-sitter-rw",
        queries = "editors/tree-sitter-rw/queries",
      },
      tier = 2,
    }
  end,
})

vim.api.nvim_create_autocmd("FileType", {
  pattern = "rw",
  callback = function()
    -- Until the parser is installed there is only vim/syntax/rw.vim.
    if pcall(vim.treesitter.start) then
      vim.bo.indentexpr = "v:lua.require'nvim-treesitter'.indentexpr()"
    end
  end,
})
