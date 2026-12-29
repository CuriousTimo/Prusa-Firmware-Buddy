/// @file
/// Network transport to the OpenPrintTag reader.
///
/// Printers without the xBuddy extension have no CAN bus, so the reader sits behind
/// a small bridge (ESP32) on the local network. The bridge only passes messages,
/// all the logic stays in the printer.
///
/// POST /api/v1/nfc, Content-Type: application/octet-stream
///   request:  u32 session (LE) | u8 accept_size | AcceptEvent | Request (rest of the body, may be empty)
///   response: serialized Event, or an empty body if there is none
///
/// - AcceptEvent, Request and Event are the same DSDL messages the CAN reader uses.
/// - If the body contains a Request, the bridge answers once it has an Event (at most ~2 s).
/// - An Event is repeated until it is accepted.
/// - A new session means the printer restarted: the bridge drops its queue and reports
///   the present tag again.
#pragma once

namespace buddy::openprinttag {

void ip_reader_task();

/// @returns whether the last exchange with the reader succeeded
[[nodiscard]] bool ip_reader_connected();

/// Loads address of the reader ([openprinttag] reader = 192.168.1.50) from the settings file on the USB drive
[[nodiscard]] bool ip_reader_load_settings();

} // namespace buddy::openprinttag
