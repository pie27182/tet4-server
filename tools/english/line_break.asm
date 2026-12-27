; The game has found out how many letters of a text fit into a line, and cuts it there. Now it goes
; back to the last blank. The tool adds two instructions: the last one that this code replaces
; ("lea eax, [esp+...]", not the same in both places), and "jmp edi".

5F                       pop    edi                 ; where to go on
8D5604                   lea    edx, [esi+4]        ; the text: in the string itself, if it is short
837E1810                 cmp    dword [esi+24], 16
7202                     jb     letters
8B12                     mov    edx, [edx]
89D9            letters: mov    ecx, ebx            ; so many of its letters fit into the line
E30C                     jecxz  cut
807C0AFF20      look:    cmp    byte [edx+ecx-1], 32
E0F9                     loopne look
7503                     jne    cut                 ; there is no blank among them
8D5901                   lea    ebx, [ecx+1]
29D8            cut:     sub    eax, ebx            ; from here on as it was
50                       push   eax
53                       push   ebx
