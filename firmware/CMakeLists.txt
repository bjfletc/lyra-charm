cmake_minimum_required(VERSION 3.16)

if(DEFINED ENV{IDF_PATH} AND DEFINED ESP_PLATFORM)
    # ESP-IDF Component build mode
    idf_component_register(
        SRCS
            "src/lyra_logger.cpp"
            "src/lyra_battery.cpp"
            "src/lyra_power.cpp"
            "src/lyra_wifi_store.cpp"
            "src/lyra_audio.cpp"
            "src/lyra_ui.cpp"
            "src/lyra_protocol.cpp"
            "src/main.cpp"
        INCLUDE_DIRS "include"
        REQUIRES nvs_flash driver esp_timer bt
    )
    return()
endif()

project(lyra_charm_firmware VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(lyra_core STATIC
    src/lyra_logger.cpp
    src/lyra_battery.cpp
    src/lyra_power.cpp
    src/lyra_wifi_store.cpp
    src/lyra_audio.cpp
    src/lyra_ui.cpp
    src/lyra_protocol.cpp
)

target_include_directories(lyra_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(lyra_core PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)

target_compile_definitions(lyra_core PUBLIC
    LYRA_NATIVE_HOST=1
)

enable_testing()

add_executable(lyra_firmware_tests
    test/test_firmware.cpp
)

target_link_libraries(lyra_firmware_tests PRIVATE lyra_core)

target_compile_options(lyra_firmware_tests PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)

add_test(NAME lyra_firmware_unit_tests COMMAND lyra_firmware_tests)
