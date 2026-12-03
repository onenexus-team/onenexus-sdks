from enum import Enum

class DirectoryIntent(str, Enum):
    Connect = "Connect",
    ConnectAndRequire = "ConnectAndRequire",
    Require = "Require",
    Replace = "Replace",

