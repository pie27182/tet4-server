; A small program for Wine, the whole file: a window that is never seen. It writes the window's
; number to its standard output, and after it whatever other programs send there (WM_COPYDATA).
; The bytes of the file stand on the left; an address is a place in the file + 400000.

4D5A0000                                        db "MZ", 0, 0           ; the first header
50450000                                        db "PE", 0, 0           ; the next one, inside it
4C010100                                        dw 0x14c, 1             ; for i386, one section
000000000000000000000000                        dd 0, 0, 0
70000301                                        dw 0x70, 0x103          ; the next header's size
0B010000000000000000000000000000                dd 0x10b, 0, 0, 0
B4000000                                        dd start - base         ; where it starts
0000000000000000                                dd 0, 0
00004000                                        dd base                 ; where it is loaded
0400000004000000                                dd 4, 4                 ; alignment, and where PE is
04000000000000000400000000000000                dd 4, 0, 4, 0           ; for Windows 4
01020000                                        dd end - base           ; its size
B4000000                                        dd start - base         ; the size of the headers
00000000                                        dd 0
02000000                                        dd 2                    ; no console
0000100000100000                                dd 0x100000, 0x1000     ; the stack
0000100000100000                                dd 0x100000, 0x1000     ; the heap
0000000002000000                                dd 0, 2                 ; two tables:
0000000000000000                                dd 0, 0                 ; no exports,
3A0100003C000000                                dd imports - base, 60   ; imports
2E74657874000000                                db ".text", 0, 0, 0     ; the section
4D010000B4000000                                dd end - start, start - base
4D010000B4000000                                dd end - start, start - base
000000000000000000000000                        dd 0, 0, 0
200000E0                                        dd 0xe0000020           ; to read, write and run

31DB                                  start:    xor ebx, ebx
535353                                          push ebx (3 times)
6AFD                                            push -3                 ; HWND_MESSAGE
535353535353                                    push ebx (6 times)
68F6014000                                      push class
53                                              push ebx
FF157E014000                                    call [CreateWindowExA]
A3FD014000                                      mov [window], eax
68FC004000                                      push received
6AFC                                            push -4                 ; GWL_WNDPROC
50                                              push eax
FF1582014000                                    call [SetWindowLongA]
6A04                                            push 4
68FD014000                                      push window
E82D000000                                      call write
535353                                more:     push ebx (3 times)
6862014000                                      push message
FF1586014000                                    call [GetMessageA]      ; it calls "received", too
EBF0                                            jmp more

; (window, message, sender, data)
31C0                                  received: xor eax, eax
837C24084A                                      cmp dword [esp+8], 0x4a ; WM_COPYDATA
7511                                            jne ignored
8B442410                                        mov eax, [esp+16]
FF7004                                          push dword [eax+4]      ; its size
FF7008                                          push dword [eax+8]      ; its address
E805000000                                      call write
B001                                            mov al, 1               ; taken
C21000                                ignored:  ret 16

; (address, size)
6A00                                  write:    push 0
6862014000                                      push message            ; for how much was written
FF742410                                        push dword [esp+16]
FF742410                                        push dword [esp+16]
6AF5                                            push -11                ; STD_OUTPUT_HANDLE
FF158E014000                                    call [GetStdHandle]
50                                              push eax
FF1592014000                                    call [WriteFile]
C20800                                          ret 8

; The functions of Windows that it uses. The zeros at the end of the table become "message", and
; Wine puts the functions' addresses into the five places after it.
000000000000000000000000              imports:  dd 0, 0, 0
E60100007E010000                                dd user32 - base, CreateWindowExA - base
000000000000000000000000                        dd 0, 0, 0
ED0100008E010000                                dd kernel32 - base, GetStdHandle - base
00000000000000000000000000000000      message:  dd 0, 0, 0, 0
000000000000000000000000                        dd 0, 0, 0
9A010000                              CreateWindowExA: dd name1 - base
AC010000                              SetWindowLongA: dd name2 - base
BD01000000000000                      GetMessageA: dd name3 - base, 0
CB010000                              GetStdHandle: dd name4 - base
DA01000000000000                      WriteFile: dd name5 - base, 0
000043726561746557696E646F7745784100  name1:    db 0, 0, "CreateWindowExA", 0
000053657457696E646F774C6F6E674100    name2:    db 0, 0, "SetWindowLongA", 0
00004765744D6573736167654100          name3:    db 0, 0, "GetMessageA", 0
000047657453746448616E646C6500        name4:    db 0, 0, "GetStdHandle", 0
0000577269746546696C6500              name5:    db 0, 0, "WriteFile", 0
75736572333200                        user32:   db "user32", 0
6B65726E656C333200                    kernel32: db "kernel32", 0
53544154494300                        class:    db "STATIC", 0
00000000                              window:   dd 0
; end
