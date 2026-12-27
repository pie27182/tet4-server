# Contributing

The server answers a client that nobody can change, so every change of what it says needs evidence.

- **No guessed replies.** Send a message only when its layout comes from the client's own code or from
  a recording, and leave a request alone whose answer is not known.
- **Label the evidence.** Give the address of the function in the client. Say *(code)* in
  [`PROTOCOL.md`](docs/PROTOCOL.md) if you have not seen it work in the running client. In
  [`RULES.md`](docs/RULES.md) say whose rule it is: the client's, a video's, or ours.
- **Short and plain.** Names that say it instead of comments; nothing that is not needed now. What
  only `Tet4.exe` needs goes into `client/`, never into `rules/`.
- **Tests.** `python3 -m unittest discover -s tests -t .` must pass, and a change brings its own.

[`ARCHITECTURE.md`](docs/ARCHITECTURE.md) shows where things are, [`DEBUGGING.md`](docs/DEBUGGING.md)
how to look at the client.

The files of the game, what is made from them (code, pictures, recordings) and real passwords never go
into this repository.

An issue tells what you did, what you expected and what happened, with the lines of the server's log. A
commit has a short subject in the imperative, then what changed and the evidence for it.
