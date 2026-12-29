#include "screen_opt_settings.hpp"
#include "screen_opt_tag_list.hpp"

#include <screen_menu.hpp>
#include <ScreenHandler.hpp>
#include <img_resources.hpp>
#if HAS_ANFC_OVER_IP()
    #include <feature/openprinttag/ip_reader.hpp>
    #include <window_msgbox.hpp>
#endif

namespace buddy::openprinttag {

using ScreenOPTSettings_ = ScreenMenu<EFooter::Off,
    MI_RETURN,
    MI_OPT_READER_STATUS,
#if HAS_ANFC_OVER_IP()
    MI_OPT_LOAD_SETTINGS,
#endif
    MI_OPT_READ_TAG>;

class ScreenOPTSettings final : public ScreenOPTSettings_ {

public:
    ScreenOPTSettings()
        : ScreenOPTSettings_(_("OPENPRINTTAG SETTINGS")) {}
};

#if HAS_ANFC_OVER_IP()
MI_OPT_READER_STATUS::MI_OPT_READER_STATUS()
    : MenuItemAutoUpdatingLabel(_("Reader Status"), [this](const std::span<char> &buffer) { StringBuilder(buffer).append_string_view(_(value() ? N_("Ready") : N_("Not detected"))); }, [](auto *) { return ip_reader_connected(); }) {}

MI_OPT_LOAD_SETTINGS::MI_OPT_LOAD_SETTINGS()
    : IWindowMenuItem(_("Load Settings")) {}

void MI_OPT_LOAD_SETTINGS::click(IWindowMenu &) {
    if (ip_reader_load_settings()) {
        MsgBoxInfo(_("Settings successfully loaded"), Responses_Ok);
    } else {
        MsgBoxError(_("Failed to load settings"), Responses_Ok);
    }
}
#else
MI_OPT_READER_STATUS::MI_OPT_READER_STATUS()
    // TODO: Tell apart several ANFC nodes (BFW-9360)
    : MenuItemCyphalNodeStatus(_("Reader Status"), xbuddy_extension::NodeName::cz_prusa3d_honeybee_nfc) {}
#endif

MI_OPT_SETTINGS::MI_OPT_SETTINGS()
    : IWindowMenuItem(string_view_utf8::MakeCPUFLASH("OpenPrintTag"), &img::openprinttag_white_16x16) {
    set_show_expand_icon();
}

void MI_OPT_SETTINGS::click(IWindowMenu &) {
    Screens::Access()->Open<ScreenOPTSettings>();
}

}; // namespace buddy::openprinttag
