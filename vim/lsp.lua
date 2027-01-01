-- The language server of rw for Neovim 0.11 or newer: errors while typing, hover (K), go to
-- definition (Ctrl-]), references (grr), rename (grn), completion (Ctrl-X Ctrl-O), and
-- formatting. Put this in init.lua, or load it from there with `dofile`.

vim.filetype.add({ extension = { rw = "rw" } })

vim.lsp.config("rwc", {
  cmd = { "rwc", "lsp" },
  filetypes = { "rw" },
  root_markers = { "rw.toml", ".git" },
})
vim.lsp.enable("rwc")

vim.api.nvim_create_autocmd("LspAttach", {
  callback = function(args)
    local client = assert(vim.lsp.get_client_by_id(args.data.client_id))
    if client.name ~= "rwc" then
      return
    end
    -- Complete while typing. Remove this if a plugin does it.
    vim.lsp.completion.enable(true, client.id, args.buf, { autotrigger = true })
    -- Format on save. Remove this if you do not want it.
    vim.api.nvim_create_autocmd("BufWritePre", {
      group = vim.api.nvim_create_augroup("rwc-format-" .. args.buf, {}),
      buffer = args.buf,
      callback = function()
        vim.lsp.buf.format({ bufnr = args.buf, id = client.id })
      end,
    })
  end,
})
