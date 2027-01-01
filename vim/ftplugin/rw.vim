" Settings for rw files.
if exists("b:did_ftplugin")
    finish
endif
let b:did_ftplugin = 1

setlocal expandtab shiftwidth=4 softtabstop=4 tabstop=4
setlocal comments=:# commentstring=#\ %s
setlocal suffixesadd=.rw

let b:undo_ftplugin = "setlocal expandtab< shiftwidth< softtabstop< tabstop< comments< commentstring< suffixesadd<"
