//! What the shell does next, from what happened. It touches nothing itself, so the tests can try every order.

/// The page's server, as the shell knows it.
#[derive(Clone, Debug, PartialEq)]
enum Server {
    Off,
    /// Started, and it has not said where it is.
    Starting,
    /// It answers at this address.
    Ready(String),
    /// Its input is closed. It may still finish a stop.
    Closing,
}

/// What has to be done now.
#[derive(Debug, PartialEq)]
pub enum Act {
    Nothing,
    StartServer,
    /// Open the window at this address, or bring it to the front.
    Show(String),
    CloseInput,
    /// The server ended with an error.
    Complain,
    Exit,
}

pub struct Life {
    server: Server,
    /// A person asked for the window, and it has to wait for the server.
    wanted: bool,
    leaving: bool,
}

impl Default for Life {
    fn default() -> Self {
        Self { server: Server::Off, wanted: false, leaving: false }
    }
}

impl Life {
    pub fn open(&mut self) -> Act {
        if self.leaving {
            return Act::Nothing;
        }
        match &self.server {
            Server::Ready(address) => Act::Show(address.clone()),
            Server::Off => self.start(),
            Server::Starting | Server::Closing => {
                self.wanted = true;
                Act::Nothing
            }
        }
    }

    fn start(&mut self) -> Act {
        self.wanted = true;
        self.server = Server::Starting;
        Act::StartServer
    }

    /// The server said where it is.
    pub fn ready(&mut self, address: String) -> Act {
        if self.server != Server::Starting {
            return Act::Nothing;
        }
        self.server = Server::Ready(address.clone());
        if std::mem::take(&mut self.wanted) {
            Act::Show(address)
        } else {
            Act::Nothing
        }
    }

    /// The window is gone. Nothing else shows the page, so the server goes too.
    pub fn window_closed(&mut self) -> Act {
        match self.server {
            Server::Starting | Server::Ready(_) => {
                self.server = Server::Closing;
                Act::CloseInput
            }
            Server::Off | Server::Closing => Act::Nothing,
        }
    }

    /// A person chose Exit.
    pub fn leave(&mut self) -> Act {
        self.leaving = true;
        if self.server == Server::Off {
            Act::Exit
        } else {
            self.window_closed()
        }
    }

    /// The server has ended, or could not be started.
    pub fn ended(&mut self, well: bool) -> Act {
        let told = std::mem::replace(&mut self.server, Server::Off) == Server::Closing;
        let wanted = std::mem::take(&mut self.wanted);
        if self.leaving {
            Act::Exit
        } else if told && wanted {
            self.start() // Open was clicked while the last one was closing
        } else if told || well {
            Act::Nothing // it also ends by itself when no page has asked for anything for a while
        } else {
            Act::Complain
        }
    }
}
