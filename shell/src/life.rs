//! What the shell does next, from what happened. It touches nothing itself, so the tests can try every order.

use std::path::PathBuf;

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

/// Where a person wants to see the page.
#[derive(Clone, Debug, PartialEq)]
pub enum Place {
    Window,
    /// In this browser, or in the default one.
    Browser(Option<PathBuf>),
}

/// What has to be done now.
#[derive(Debug, PartialEq)]
pub enum Act {
    Nothing,
    StartServer,
    /// Open the window at this address, or bring it to the front.
    Show(String),
    /// Open this address in a browser.
    Browse(String, Option<PathBuf>),
    CloseInput,
    /// The server ended with an error.
    Complain,
    /// The server did not say where it is. Close its input, and wait for it no longer.
    GiveUp,
    Exit,
}

pub struct Life {
    server: Server,
    /// A person asked for the page, and has to wait for the server.
    wanted: Option<Place>,
    /// A browser has the page of this server too. The server then outlives the window, and ends by itself when no page
    /// has asked for anything for a while.
    lent: bool,
    leaving: bool,
}

impl Default for Life {
    fn default() -> Self {
        Self { server: Server::Off, wanted: None, lent: false, leaving: false }
    }
}

impl Life {
    /// Open the window.
    pub fn open(&mut self) -> Act {
        self.open_in(Place::Window)
    }

    pub fn open_in(&mut self, place: Place) -> Act {
        if self.leaving {
            return Act::Nothing;
        }
        match &self.server {
            Server::Ready(address) => {
                let address = address.clone();
                self.show(address, place)
            }
            Server::Off => self.start(place),
            Server::Starting | Server::Closing => {
                self.wanted = Some(place);
                Act::Nothing
            }
        }
    }

    fn show(&mut self, address: String, place: Place) -> Act {
        match place {
            Place::Window => Act::Show(address),
            Place::Browser(program) => {
                self.lent = true;
                Act::Browse(address, program)
            }
        }
    }

    /// Without an engine for the window, the default browser gets the page.
    pub fn without_engine(&mut self, act: Act) -> Act {
        match act {
            Act::Show(address) => self.show(address, Place::Browser(None)),
            other => other,
        }
    }

    fn start(&mut self, place: Place) -> Act {
        self.wanted = Some(place);
        self.lent = false;
        self.server = Server::Starting;
        Act::StartServer
    }

    /// The server said where it is.
    pub fn ready(&mut self, address: String) -> Act {
        if self.server != Server::Starting {
            return Act::Nothing;
        }
        self.server = Server::Ready(address.clone());
        match self.wanted.take() {
            Some(place) => self.show(address, place),
            None => Act::Nothing,
        }
    }

    /// The window is gone. When nothing else shows the page, the server goes too.
    pub fn window_closed(&mut self) -> Act {
        if self.lent || matches!(self.wanted, Some(Place::Browser(_))) {
            Act::Nothing
        } else {
            self.close()
        }
    }

    fn close(&mut self) -> Act {
        match self.server {
            Server::Starting | Server::Ready(_) => {
                self.server = Server::Closing;
                self.wanted = None; // whoever closes the window does not wait for it any more
                Act::CloseInput
            }
            Server::Off | Server::Closing => Act::Nothing,
        }
    }

    /// Showing the page failed. Only when no window is there does nothing show it, and its server can go.
    pub fn not_shown(&mut self, window: bool) -> Act {
        if window {
            Act::Nothing
        } else {
            self.window_closed()
        }
    }

    /// Whether the server has something to do that it may never finish: to say where it is, or to end.
    pub fn waits(&self) -> bool {
        matches!(self.server, Server::Starting | Server::Closing)
    }

    /// It took too long. Nothing here ends a process, so the server is left alone: its input is closed, and it ends
    /// by itself when it sees that, also while it still starts. Whatever it still says is for nobody.
    pub fn late(&mut self) -> Act {
        if self.leaving {
            return Act::Exit;
        }
        let wanted = self.wanted.take();
        match (std::mem::replace(&mut self.server, Server::Off), wanted) {
            (Server::Starting, _) => Act::GiveUp,
            (Server::Closing, Some(place)) => self.start(place),
            _ => Act::Nothing,
        }
    }

    /// A person chose Exit.
    pub fn leave(&mut self) -> Act {
        self.leaving = true;
        if self.server == Server::Off {
            Act::Exit
        } else {
            self.close()
        }
    }

    /// The server has ended, or could not be started.
    pub fn ended(&mut self, well: bool) -> Act {
        let told = std::mem::replace(&mut self.server, Server::Off) == Server::Closing;
        let wanted = self.wanted.take();
        self.lent = false;
        match wanted {
            _ if self.leaving => Act::Exit,
            Some(place) if told => self.start(place), // Open was clicked while the last one was closing
            _ if told || well => Act::Nothing, // it also ends by itself when no page has asked for anything for a while
            _ => Act::Complain,
        }
    }
}
