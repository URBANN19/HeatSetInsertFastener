from commands.insertFastener import entry as insertFastener

commands = [
    insertFastener,
]


def start():
    for command in commands:
        command.start()


def stop():
    for command in commands:
        command.stop()
