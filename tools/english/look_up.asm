; What the game does now with a text before it draws it: look for every Korean word (or words) of
; the table in the text, and draw the English one instead. The bytes of the code stand on the left.
; It runs right after a "call" that jumps over the table: "pop ebx" gives the place of the table.

5B                       pop    ebx                 ; 4096 bytes for the new text, and the table
89DF                     mov    edi, ebx
8B7508                   mov    esi, [ebp+8]        ; the text
8B550C                   mov    edx, [ebp+12]       ; its length, or -1: up to a zero
85F6                     test   esi, esi
746A                     je     asis
8D83A00F0000    letter:  lea    eax, [ebx+4000]
39C7                     cmp    edi, eax
7760                     ja     asis                ; it is too long
85D2                     test   edx, edx
7453                     je     finish
803E00                   cmp    byte [esi], 0
744E                     je     finish
7948                     jns    copy                ; a Latin letter
807FFF00                 cmp    byte [edi-1], 0
7842                     js     copy                ; not the beginning of a word
8D8300100000             lea    eax, [ebx+4096]
0FB608          entry:   movzx  ecx, byte [eax]
E337                     jecxz  copy                ; the end of the table
40                       inc    eax
39CA                     cmp    edx, ecx
7229                     jb     next                ; less than this is left
60                       pushad
89C7                     mov    edi, eax
F3A6                     repe   cmpsb
751F                     jne    other
3B542418                 cmp    edx, [esp+24]       ; (ecx)
7405                     je     same                ; nothing follows
803E00                   cmp    byte [esi], 0
7814                     js     other               ; the word goes on
61              same:    popad
01CE                     add    esi, ecx
29CA                     sub    edx, ecx
01C8                     add    eax, ecx
8A08            write:   mov    cl, [eax]
40                       inc    eax
880F                     mov    [edi], cl
47                       inc    edi
84C9                     test   cl, cl
75F6                     jne    write
4F                       dec    edi
EBAF                     jmp    letter
61              other:   popad
01C8                     add    eax, ecx
40              next:    inc    eax
8078FF00                 cmp    byte [eax-1], 0
75F9                     jne    next
EBC4                     jmp    entry
A4              copy:    movsb
4A                       dec    edx
EB9F                     jmp    letter
C60700          finish:  mov    byte [edi], 0
89DE                     mov    esi, ebx
83CFFF                   or     edi, -1
C3                       ret
8B7508          asis:    mov    esi, [ebp+8]
8B7D0C                   mov    edi, [ebp+12]
C3                       ret
