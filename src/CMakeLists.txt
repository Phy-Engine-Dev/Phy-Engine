cmake_minimum_required(VERSION 3.15)

project(test_phy_engine LANGUAGES C CXX)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED True)

# Respect user-provided build type (e.g. -DCMAKE_BUILD_TYPE=Release).
# If not set (single-config generators like Ninja/Make), default to Release.
if(NOT CMAKE_CONFIGURATION_TYPES AND NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
    set_property(CACHE CMAKE_BUILD_TYPE PROPERTY STRINGS Debug Release RelWithDebInfo MinSizeRel)
endif()

include_directories(${CMAKE_SOURCE_DIR}/../include)

option(PHY_ENGINE_ENABLE_CUDA_PE_SYNTH "Enable CUDA acceleration for pe_synth (Clang CUDA, no nvcc)" OFF)
option(PHY_ENGINE_ENABLE_EMBEDDED_YOSYS "Link vendored Yosys and ABC into verilog2plsav" ON)
set(PHY_ENGINE_CUDA_PATH "/usr/local/cuda" CACHE PATH "CUDA toolkit root path (for Clang CUDA)")
set(PHY_ENGINE_CUDA_PE_SYNTH_ARCH "sm_70" CACHE STRING "CUDA GPU arch for pe_synth CUDA backend (e.g. sm_70)")
option(PHY_ENGINE_USE_LEVELDB "Enable vendored LevelDB (include/leveldb)" ON)
if(PHY_ENGINE_USE_LEVELDB)
    # Prevent pulling LevelDB's own tests/benchmarks when used as a subproject.
    set(LEVELDB_BUILD_TESTS OFF CACHE BOOL "" FORCE)
    set(LEVELDB_BUILD_BENCHMARKS OFF CACHE BOOL "" FORCE)
    set(LEVELDB_INSTALL OFF CACHE BOOL "" FORCE)

    # LevelDB public headers live in include/leveldb/include/leveldb/.
    include_directories(${CMAKE_SOURCE_DIR}/../include/leveldb/include)

    add_subdirectory(${CMAKE_SOURCE_DIR}/../include/leveldb ${CMAKE_BINARY_DIR}/leveldb EXCLUDE_FROM_ALL)

    # LevelDB enables `-Werror` for its own build when Clang thread-safety is available,
    # but it is added as a PUBLIC option and would leak into Phy-Engine targets.
    if(TARGET leveldb)
        get_target_property(_leveldb_iface_opts leveldb INTERFACE_COMPILE_OPTIONS)
        if(_leveldb_iface_opts AND NOT _leveldb_iface_opts STREQUAL "INTERFACE_COMPILE_OPTIONS-NOTFOUND")
            list(REMOVE_ITEM _leveldb_iface_opts -Werror -Wthread-safety)
            set_property(TARGET leveldb PROPERTY INTERFACE_COMPILE_OPTIONS "${_leveldb_iface_opts}")
        endif()
    endif()
endif()

# Keep Phy-Engine compile flags from leaking into vendored deps (like LevelDB).
if (MSVC)
    add_compile_options(/nologo /Zc:preprocessor /utf-8 /DNOMINMAX /bigobj /GR-)
else()
    add_compile_options(-Wall -Wextra -Wno-braced-scalar-init -fno-unwind-tables)
    if (WIN32)
        add_compile_options(-finput-charset=utf-8 -fexec-charset=utf-8)
    endif()
endif()
if (WIN32)
    link_libraries(ntdll)
endif()

# 添加这一行来编译phyengine.dll
add_library(phyengine SHARED dll_main.cpp circuit_observe.cpp)
if(PHY_ENGINE_USE_LEVELDB)
    # Allow linking LevelDB into shared libs on platforms that require PIC.
    set_property(TARGET leveldb PROPERTY POSITION_INDEPENDENT_CODE ON)
    target_link_libraries(phyengine PRIVATE leveldb)
endif()

# verilog -> PE netlist -> PhysicsLab .sav (with IO auto-placement)
add_executable(verilog2plsav verilog2plsav.cpp)
if(PHY_ENGINE_ENABLE_EMBEDDED_YOSYS)
    include("${CMAKE_CURRENT_LIST_DIR}/../cmake/EmbeddedYosys.cmake")
    target_sources(verilog2plsav PRIVATE embedded_yosys.cpp yosys_netlist.cpp physicslab_extract.cpp)
    target_compile_definitions(verilog2plsav PRIVATE PHY_ENGINE_ENABLE_EMBEDDED_YOSYS=1)
    target_link_libraries(verilog2plsav PRIVATE phy_embedded_yosys)
    option(PHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS "Build embedded frontend integration checks" OFF)
    if(PHY_ENGINE_BUILD_EMBEDDED_YOSYS_TESTS)
        enable_testing()
        add_executable(embedded_yosys_bridge
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/embedded_yosys_bridge.cpp"
            embedded_yosys.cpp yosys_netlist.cpp physicslab_extract.cpp)
        target_link_libraries(embedded_yosys_bridge PRIVATE phy_embedded_yosys)
        add_test(NAME embedded_yosys_bridge COMMAND embedded_yosys_bridge)
        add_executable(yosys_netlist_enabled_ff
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/yosys_netlist_enabled_ff.cpp"
            yosys_netlist.cpp)
        add_test(NAME yosys_netlist_enabled_ff COMMAND yosys_netlist_enabled_ff)
        add_executable(physicslab_extract
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/physicslab_extract.cpp"
            physicslab_extract.cpp yosys_netlist.cpp)
        target_link_libraries(physicslab_extract PRIVATE phy_embedded_yosys)
        add_test(NAME physicslab_extract COMMAND physicslab_extract)
        add_executable(digital_ff_snapshot
            "${CMAKE_CURRENT_LIST_DIR}/../test/0015.verilog_compile/digital_ff_snapshot.cpp")
        add_test(NAME digital_ff_snapshot COMMAND digital_ff_snapshot)
        add_executable(digital_event_budget
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/digital_event_budget.cpp")
        add_test(NAME digital_event_budget COMMAND digital_event_budget)
        add_executable(pl_export_roundtrip
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/pl_export_roundtrip.cpp")
        target_link_libraries(pl_export_roundtrip PRIVATE phyengine)
        add_test(NAME pl_export_roundtrip COMMAND pl_export_roundtrip)
        add_executable(subtractor_physical
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/subtractor_physical.cpp")
        target_link_libraries(subtractor_physical PRIVATE phyengine)
        add_test(NAME subtractor_physical COMMAND subtractor_physical)
        add_executable(mapped_cpu_sim
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/mapped_cpu_sim.cpp"
            embedded_yosys.cpp yosys_netlist.cpp physicslab_extract.cpp)
        target_link_libraries(mapped_cpu_sim PRIVATE phy_embedded_yosys phyengine)
        add_executable(saved_cpu_trace
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/saved_cpu_trace.cpp")
        target_link_libraries(saved_cpu_trace PRIVATE phyengine)
        add_executable(saved_tetris16_sim
            "${CMAKE_CURRENT_LIST_DIR}/../test/0036.tetris16x16/saved_tetris16_sim.cpp")
        target_link_libraries(saved_tetris16_sim PRIVATE phyengine)
        add_executable(tetris16_clock_bridge
            "${CMAKE_CURRENT_LIST_DIR}/../test/0036.tetris16x16/tetris16_clock_bridge.cpp")
        add_test(NAME tetris16_clock_bridge COMMAND tetris16_clock_bridge)
        add_executable(async_reset_roundtrip
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/async_reset_roundtrip.cpp"
            embedded_yosys.cpp yosys_netlist.cpp physicslab_extract.cpp)
        target_link_libraries(async_reset_roundtrip PRIVATE phy_embedded_yosys phyengine)
        add_executable(native_async_export
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/native_async_export.cpp")
        target_link_libraries(native_async_export PRIVATE phyengine)
        add_test(NAME native_async_export COMMAND native_async_export)
        option(PHY_ENGINE_BUILD_RTL_ORACLE_TESTS "Run independent Icarus RTL reset oracles" OFF)
        set(PHY_ENGINE_IVERILOG_TOOLS_ROOT "" CACHE PATH "Icarus prefix containing bin/iverilog and bin/vvp")
        add_executable(yosys_zero_width_share
            "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/zero_width_share.cpp")
        target_link_libraries(yosys_zero_width_share PRIVATE phy_embedded_yosys)
        if(EXISTS "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}/bin/iverilog")
            add_test(NAME yosys_zero_width_share
                COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/run_zero_width_share.py"
                --fixture "$<TARGET_FILE:yosys_zero_width_share>"
                --iverilog-root "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}"
                --output "${CMAKE_BINARY_DIR}/zero-width-share-validation")
        endif()
        set(PHY_ENGINE_ASYNC_RESET_BASELINE_BINARY "" CACHE FILEPATH "Optional frozen converter for reset negative controls")
        if(PHY_ENGINE_BUILD_RTL_ORACLE_TESTS)
            if(NOT EXISTS "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}/bin/iverilog")
                message(FATAL_ERROR "RTL oracle tests require PHY_ENGINE_IVERILOG_TOOLS_ROOT")
            endif()
            set(_phy_async_oracle_args
                --binary "$<TARGET_FILE:verilog2plsav>" --check "$<TARGET_FILE:async_reset_roundtrip>"
                --repo "${CMAKE_CURRENT_LIST_DIR}/.." --output "${CMAKE_BINARY_DIR}/async-reset-validation"
                --iverilog-root "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}")
            if(PHY_ENGINE_ASYNC_RESET_BASELINE_BINARY)
                list(APPEND _phy_async_oracle_args --baseline-binary "${PHY_ENGINE_ASYNC_RESET_BASELINE_BINARY}")
            endif()
            add_test(NAME async_reset_acceptance
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/async_reset_validation.py"
                ${_phy_async_oracle_args})
            add_test(NAME tetris16_acceptance
                COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/../test/0036.tetris16x16/validate.py"
                --binary "$<TARGET_FILE:verilog2plsav>" --check "$<TARGET_FILE:saved_tetris16_sim>"
                --repo "${CMAKE_CURRENT_LIST_DIR}/.." --output "${CMAKE_BINARY_DIR}/tetris16-validation"
                --iverilog-root "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}")
        endif()
        add_test(NAME mapped_8086 COMMAND mapped_cpu_sim --source
            "${CMAKE_CURRENT_LIST_DIR}/../test/0033.8086_subset/x8086_top.v" 8086 4 x8086_top 4096)
        add_test(NAME mapped_rv32i COMMAND mapped_cpu_sim --source
            "${CMAKE_CURRENT_LIST_DIR}/../test/0034.riscv_compact/rv32i_top.v" riscv 4 rv32i_top 65536)
        add_test(NAME cpu_export_acceptance
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/cpu_export.py"
            --binary "$<TARGET_FILE:verilog2plsav>" --repo "${CMAKE_CURRENT_LIST_DIR}/.."
            --output "${CMAKE_BINARY_DIR}/cpu-exports")
        add_test(NAME saved_8086 COMMAND mapped_cpu_sim --sav "${CMAKE_BINARY_DIR}/cpu-exports/x8086_top-O4.sav" 8086)
        add_test(NAME saved_rv32i COMMAND mapped_cpu_sim --sav "${CMAKE_BINARY_DIR}/cpu-exports/rv32i_top-O4.sav" riscv 4 rv32i_top 65536)
        set_tests_properties(saved_8086 saved_rv32i PROPERTIES DEPENDS cpu_export_acceptance)
        add_test(NAME mapped_cpu_program_saves
            COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_LIST_DIR}/../test/embedded_yosys/mapped_cpu_export_suite.py"
            --binary "$<TARGET_FILE:verilog2plsav>" --runner "$<TARGET_FILE:mapped_cpu_sim>"
            --repo "${CMAKE_CURRENT_LIST_DIR}/.." --output "${CMAKE_BINARY_DIR}/mapped-program-saves" --level 4)
        option(PHY_ENGINE_BUILD_CHAT_TESTS "Build and validate the complete tiny neural chat example" OFF)
        if(PHY_ENGINE_BUILD_CHAT_TESTS)
            if(NOT EXISTS "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}/bin/iverilog")
                message(FATAL_ERROR "Chat tests require PHY_ENGINE_IVERILOG_TOOLS_ROOT")
            endif()
            set(_phy_chat_dir "${CMAKE_CURRENT_LIST_DIR}/../test/0035.chat_llm")
            add_executable(saved_chat_sim "${_phy_chat_dir}/saved_chat_sim.cpp")
            target_link_libraries(saved_chat_sim PRIVATE phyengine)
            add_executable(chat_clock_bridge "${_phy_chat_dir}/clock_bridge.cpp")
            add_test(NAME chat_clock_bridge COMMAND chat_clock_bridge)
            add_test(NAME chat_rtl
                COMMAND "${Python3_EXECUTABLE}" "${_phy_chat_dir}/run_rtl_tests.py"
                --repo "${CMAKE_CURRENT_LIST_DIR}/.." --iverilog-root "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}"
                --output "${CMAKE_BINARY_DIR}/chat-rtl-validation")
            add_test(NAME chat_export
                COMMAND "${Python3_EXECUTABLE}" "${_phy_chat_dir}/export_chat.py"
                --binary "$<TARGET_FILE:verilog2plsav>" --repo "${CMAKE_CURRENT_LIST_DIR}/.."
                --output "${CMAKE_BINARY_DIR}/chat-byte-final-exports" --levels 1 4)
            add_test(NAME chat_saved
                COMMAND "${Python3_EXECUTABLE}" "${_phy_chat_dir}/validate_chat.py"
                --runner "$<TARGET_FILE:saved_chat_sim>"
                --oracle "${CMAKE_BINARY_DIR}/chat-rtl-validation/chat-oracle.jsonl"
                --saves "${CMAKE_BINARY_DIR}/chat-byte-final-exports/chat-byte-O1.sav"
                        "${CMAKE_BINARY_DIR}/chat-byte-final-exports/chat-byte-O4.sav"
                --output "${CMAKE_BINARY_DIR}/chat-byte-acceptance"
                --rtl-summary "${CMAKE_BINARY_DIR}/chat-rtl-validation/summary.json")
            set_tests_properties(chat_saved PROPERTIES DEPENDS "chat_rtl;chat_export")
            set_tests_properties(chat_rtl chat_export chat_saved PROPERTIES TIMEOUT 7200)
        endif()
        option(PHY_ENGINE_BUILD_ULTRATINY_CHAT_TESTS "Validate the independent sub-5000-component neural chat example" OFF)
        if(PHY_ENGINE_BUILD_ULTRATINY_CHAT_TESTS)
            if(NOT EXISTS "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}/bin/iverilog")
                message(FATAL_ERROR "Ultra-tiny chat tests require PHY_ENGINE_IVERILOG_TOOLS_ROOT")
            endif()
            set(_phy_ultratiny_dir "${CMAKE_CURRENT_LIST_DIR}/../test/0037.chat_ultratiny")
            if(TARGET saved_chat_sim)
                set(_phy_ultratiny_runner "$<TARGET_FILE:saved_chat_sim>")
            else()
                add_executable(ultratiny_saved_sim "${CMAKE_CURRENT_LIST_DIR}/../test/0035.chat_llm/saved_chat_sim.cpp")
                target_link_libraries(ultratiny_saved_sim PRIVATE phyengine)
                set(_phy_ultratiny_runner "$<TARGET_FILE:ultratiny_saved_sim>")
            endif()
            if(TARGET chat_clock_bridge)
                set(_phy_ultratiny_bridge "$<TARGET_FILE:chat_clock_bridge>")
            else()
                add_executable(ultratiny_clock_bridge "${CMAKE_CURRENT_LIST_DIR}/../test/0035.chat_llm/clock_bridge.cpp")
                set(_phy_ultratiny_bridge "$<TARGET_FILE:ultratiny_clock_bridge>")
            endif()
            add_test(NAME ultratiny_rtl
                COMMAND "${Python3_EXECUTABLE}" "${_phy_ultratiny_dir}/verification/run_rtl.py"
                --repo "${CMAKE_CURRENT_LIST_DIR}/.." --iverilog-root "${PHY_ENGINE_IVERILOG_TOOLS_ROOT}"
                --output "${CMAKE_BINARY_DIR}/chat-ultratiny-rtl")
            add_test(NAME ultratiny_export
                COMMAND "${Python3_EXECUTABLE}" "${_phy_ultratiny_dir}/export.py"
                --binary "$<TARGET_FILE:verilog2plsav>" --repo "${CMAKE_CURRENT_LIST_DIR}/.."
                --output "${CMAKE_BINARY_DIR}/chat-ultratiny-exports" --levels 4)
            add_test(NAME ultratiny_saved
                COMMAND "${Python3_EXECUTABLE}" "${_phy_ultratiny_dir}/verification/validate_saved.py"
                --runner "${_phy_ultratiny_runner}"
                --oracle "${CMAKE_BINARY_DIR}/chat-ultratiny-rtl/tiny-oracle.jsonl"
                --saves "${CMAKE_BINARY_DIR}/chat-ultratiny-exports"
                --output "${CMAKE_BINARY_DIR}/chat-ultratiny-saved"
                --rtl-summary "${CMAKE_BINARY_DIR}/chat-ultratiny-rtl/summary.json"
                --bridge-runner "${_phy_ultratiny_bridge}")
            set_tests_properties(ultratiny_saved PROPERTIES DEPENDS "ultratiny_rtl;ultratiny_export")
            set_tests_properties(ultratiny_rtl ultratiny_export ultratiny_saved PROPERTIES TIMEOUT 3600)
        endif()
    endif()
endif()

# Compact, paginated schematic plus authoritative netlist for vision agents.
add_executable(circuit_view circuit_view.cpp)

# verilog -> PENL (LevelDB-backed) export
if(PHY_ENGINE_USE_LEVELDB)
    add_executable(verilog2penl verilog2penl.cpp)
    target_link_libraries(verilog2penl PRIVATE leveldb)
endif()

if(PHY_ENGINE_ENABLE_CUDA_PE_SYNTH)
    if(NOT CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        message(FATAL_ERROR "PHY_ENGINE_ENABLE_CUDA_PE_SYNTH requires Clang as C++ compiler (set -DCMAKE_CXX_COMPILER=clang++).")
    endif()

    if(NOT EXISTS "${PHY_ENGINE_CUDA_PATH}/include/cuda_runtime.h")
        message(FATAL_ERROR "CUDA headers not found at ${PHY_ENGINE_CUDA_PATH}/include (set -DPHY_ENGINE_CUDA_PATH=/usr/local/cuda).")
    endif()

    set(_phy_cuda_lib_dirs
        "${PHY_ENGINE_CUDA_PATH}/lib64"
        "${PHY_ENGINE_CUDA_PATH}/targets/x86_64-linux/lib"
    )
    find_library(PHY_ENGINE_CUDART_LIBRARY cudart HINTS ${_phy_cuda_lib_dirs} REQUIRED)

    set(_phy_pe_synth_cuda_src "${CMAKE_SOURCE_DIR}/pe_synth_cuda_u64_cones.cu")
    set_source_files_properties("${_phy_pe_synth_cuda_src}" PROPERTIES LANGUAGE CXX)
    add_library(pe_synth_cuda STATIC "${_phy_pe_synth_cuda_src}")
    # This static library is linked into libphyengine.so; ensure its objects are built with -fPIC.
    set_property(TARGET pe_synth_cuda PROPERTY POSITION_INDEPENDENT_CODE ON)
    target_include_directories(pe_synth_cuda PRIVATE "${CMAKE_SOURCE_DIR}/../include" "${PHY_ENGINE_CUDA_PATH}/include")
    target_compile_options(pe_synth_cuda PRIVATE -x cuda "--cuda-path=${PHY_ENGINE_CUDA_PATH}" "--cuda-gpu-arch=${PHY_ENGINE_CUDA_PE_SYNTH_ARCH}")
    target_link_options(pe_synth_cuda INTERFACE "--cuda-path=${PHY_ENGINE_CUDA_PATH}" "--cuda-gpu-arch=${PHY_ENGINE_CUDA_PE_SYNTH_ARCH}")
    target_link_libraries(pe_synth_cuda PUBLIC ${PHY_ENGINE_CUDART_LIBRARY})

    target_compile_definitions(pe_synth_cuda PRIVATE PHY_ENGINE_ENABLE_CUDA_PE_SYNTH=1)
    target_compile_definitions(verilog2plsav PRIVATE PHY_ENGINE_ENABLE_CUDA_PE_SYNTH=1)
    target_link_libraries(verilog2plsav PRIVATE pe_synth_cuda)
    if(PHY_ENGINE_USE_LEVELDB)
        target_compile_definitions(verilog2penl PRIVATE PHY_ENGINE_ENABLE_CUDA_PE_SYNTH=1)
        target_link_libraries(verilog2penl PRIVATE pe_synth_cuda)
    endif()
    target_compile_definitions(phyengine PRIVATE PHY_ENGINE_ENABLE_CUDA_PE_SYNTH=1)
    target_link_libraries(phyengine PRIVATE pe_synth_cuda)

    # Allow running without setting LD_LIBRARY_PATH for CUDA libs.
    foreach(_dir IN LISTS _phy_cuda_lib_dirs)
        if(EXISTS "${_dir}")
            target_link_options(verilog2plsav PRIVATE "-Wl,-rpath,${_dir}")
            if(PHY_ENGINE_USE_LEVELDB)
                target_link_options(verilog2penl PRIVATE "-Wl,-rpath,${_dir}")
            endif()
            target_link_options(phyengine PRIVATE "-Wl,-rpath,${_dir}")
        endif()
    endforeach()
endif()
