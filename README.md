# WhiskersPilot installer

`w` is openpilot's own installer (`openpilot/selfdrive/ui/installer/installer.cc`, MIT license, built by comma.ai), set to install the
`whiskerspilot` branch of this repository. On the setup screen of a comma 3X with AGNOS 14 or newer, choose Custom Software and enter

    github.com/adventure-gpt/openpilot/raw/installer/w

It is the same file that `installer.comma.ai/adventure-gpt/whiskerspilot` gives out. The setup screen sends the device's serial number
along with this download, so taking it from here keeps comma from being told that this device installs WhiskersPilot.

SHA-256: b49931c7964009de1762a91278b3095e8216f760db4141ceca57e450f2a461c1
