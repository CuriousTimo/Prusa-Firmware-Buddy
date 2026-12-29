/// @file
#pragma once

#include <ScreenFactory.hpp>
#include <i_window_menu_item.hpp>
#include <option/has_anfc_over_ip.h>
#if HAS_ANFC_OVER_IP()
    #include <WindowItemFormatableLabel.hpp>
#else
    #include <gui/menu_item/menu_item_cyphal_node_status.hpp>
#endif

namespace buddy::openprinttag {

/// Menu item that opens an OpenPrintTag settings screen
class MI_OPT_SETTINGS final : public IWindowMenuItem {
public:
    MI_OPT_SETTINGS();
    void click(IWindowMenu &) override;
};

#if HAS_ANFC_OVER_IP()
class MI_OPT_READER_STATUS final : public MenuItemAutoUpdatingLabel<bool> {
public:
    MI_OPT_READER_STATUS();
};

/// Loads address of the reader from the ini file on the USB drive
class MI_OPT_LOAD_SETTINGS final : public IWindowMenuItem {
public:
    MI_OPT_LOAD_SETTINGS();
    void click(IWindowMenu &) override;
};
#else
class MI_OPT_READER_STATUS final : public MenuItemCyphalNodeStatus {
public:
    MI_OPT_READER_STATUS();
};
#endif

}; // namespace buddy::openprinttag
