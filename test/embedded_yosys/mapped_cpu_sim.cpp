#include "mapped_cpu_circuit.h"
#include "../../src/embedded_yosys.h"
#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <filesystem>
#include <array>
#include <fstream>
#include <functional>
#include <iostream>
#include <memory>
#include <sstream>

namespace
{
struct sav_cpu_circuit
{
    using experiment = phy_engine::phy_lab_wrapper::experiment;
    experiment ex;
    phy_engine::phy_lab_wrapper::pe::circuit circuit;
    struct port { std::string id; unsigned low{}, width{1}; };
    std::unordered_map<std::string, std::vector<port>> inputs{};
    std::unordered_map<std::string, std::vector<port>> outputs{};

    explicit sav_cpu_circuit(std::filesystem::path const& path) : ex(experiment::load(path)), circuit(phy_engine::phy_lab_wrapper::pe::circuit::build_from(ex))
    {
        for(auto const& element: ex.elements())
        {
            auto const& data = element.data();
            if(!data.contains("Label") || !data["Label"].is_string()) { continue; }
            auto const label = data["Label"].get<std::string>();
            auto const model = data.value("ModelID", "");
            bool const input = model == "Logic Input" || model == "8bit Input";
            if(!input && model != "Logic Output" && model != "Eight Bit Display" && model != "8bit Display") { continue; }
            auto const open = label.find('[');
            std::string const base = label.substr(0, open);
            port out{element.identifier()};
            if(open != std::string::npos)
            {
                auto const colon = label.find(':', open);
                if(colon == std::string::npos) { out.low = std::stoul(label.substr(open+1)); }
                else
                {
                    auto const high = std::stoul(label.substr(open+1, colon-open-1));
                    out.low = std::stoul(label.substr(colon+1));
                    out.width = static_cast<unsigned>(high-out.low+1);
                }
            }
            (input ? inputs : outputs)[base].push_back(std::move(out));
        }
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
        settle();
    }
    void set(std::string const& name, std::uint64_t value)
    {
        for(auto const& port: inputs.at(name))
        {
            auto& data = ex.get_element(port.id).data();
            auto const part = (value >> port.low) & ((std::uint64_t{1} << port.width)-1u);
            data["Properties"][port.width == 1 ? "开关" : "十进制"] = part;
        }
    }
    void settle()
    {
        circuit.sync_inputs_from_pl(ex);
        circuit.digital_clk();
        circuit.write_back_to_pl(ex, circuit.sample_now());
    }
    std::uint64_t read(std::string const& name) const
    {
        std::uint64_t value{};
        for(auto const& port: outputs.at(name))
        {
            auto const& data = ex.get_element(port.id).data();
            auto const part = port.width == 1 ? static_cast<std::uint64_t>(data["Properties"].value("状态", 0.0) != 0.0)
                                            : static_cast<std::uint64_t>(data["Statistics"].value("十进制", 0.0));
            value |= part << port.low;
        }
        return value;
    }
    bool has_output(std::string const& name) const { return outputs.contains(name); }
};

template<class Circuit>
std::uint32_t read_debug_register(Circuit& circuit, unsigned reg)
{
    std::uint32_t actual{};
    for(unsigned byte{}; byte < 4; ++byte)
    {
        circuit.set("clk", 0); circuit.set("debug_reg", reg); circuit.set("debug_byte", byte); circuit.settle();
        bool valid{};
        for(unsigned wait{}; wait < 128; ++wait)
        {
            circuit.set("clk", 1); circuit.settle();
            if(circuit.read("debug_valid"))
            { actual |= static_cast<std::uint32_t>(circuit.read("debug_data")) << (8u*byte); valid = true; break; }
            circuit.set("clk", 0); circuit.settle();
        }
        if(!valid) { throw std::runtime_error("mapped CPU debug scan did not become valid"); }
    }
    return actual;
}

template<class Circuit>
void run(Circuit& circuit, std::string const& kind, unsigned limit, nlohmann::json const* expected_outputs = nullptr,
         nlohmann::json const* expected_uart = nullptr, nlohmann::json const* expected_debug = nullptr)
{
    auto check = [&](char const* output, std::uint64_t expected) {
        auto const actual = circuit.read(output);
        if(actual != expected) { throw std::runtime_error(std::string(output) + "=" + std::to_string(actual) + ", expected " + std::to_string(expected)); }
    };
    circuit.set("clk", 0); circuit.set("rst_n", 0); circuit.settle();
    circuit.set("clk", 1); circuit.settle();
    circuit.set("clk", 0); circuit.settle();
    circuit.set("rst_n", 1); circuit.settle();
    std::vector<std::uint64_t> uart{};
    unsigned cycle{};
    for(; cycle < limit; ++cycle)
    {
        circuit.set("clk", 1); circuit.settle();
        if(expected_uart != nullptr && circuit.read("uart_valid")) { uart.push_back(circuit.read("uart_data")); }
        if(circuit.read("faulted") && expected_outputs == nullptr)
        { throw std::runtime_error("mapped CPU faulted at cycle " + std::to_string(cycle) + ", code " + std::to_string(circuit.read("fault_code"))); }
        if(circuit.read("halted") || circuit.read("faulted")) { break; }
        circuit.set("clk", 0); circuit.settle();
    }
    if(cycle == limit) { throw std::runtime_error("mapped CPU did not halt within cycle limit"); }
    if(expected_outputs != nullptr)
    {
        for(auto const& [output, value]: expected_outputs->items()) { check(output.c_str(), value.get<std::uint64_t>()); }
    }
    else if(kind == "8086") { check("ax", 30); check("cx", 20); check("bx", 30); }
    else if(kind == "riscv")
    {
        check("done", 1); check("halt_reason", 2);
        if(circuit.has_output("x1"))
        { check("x1", 10); check("x2", 20); check("x3", 30); check("x4", 30); check("x5", 30); check("x10", 1); }
        else
        {
            std::array<std::pair<unsigned, std::uint32_t>, 6> const registers{{{1,10},{2,20},{3,30},{4,30},{5,30},{10,1}}};
            for(auto const [reg, expected]: registers)
            {
                auto const actual = read_debug_register(circuit, reg);
                if(actual != expected) { throw std::runtime_error("debug x" + std::to_string(reg) + "=" + std::to_string(actual) + ", expected " + std::to_string(expected)); }
            }
        }
    }
    else { throw std::runtime_error("unknown CPU kind"); }
    if(expected_uart != nullptr && uart != expected_uart->get<std::vector<std::uint64_t>>())
    { throw std::runtime_error("mapped CPU UART byte sequence differs from reference program"); }
    if(expected_debug != nullptr)
    {
        for(auto const& [reg, value]: expected_debug->items())
        {
            auto const actual = read_debug_register(circuit, std::stoul(reg));
            if(actual != value.get<std::uint32_t>())
            { throw std::runtime_error("debug x" + reg + "=" + std::to_string(actual) + ", expected " + value.dump()); }
        }
    }
    std::cout << "Mapped " << kind << " CPU passed, halt cycle " << cycle+1 << '\n';
}
}

int main(int argc, char** argv)
{
    try
    {
        if(argc < 4) { throw std::runtime_error("usage: mapped_cpu_sim --source|--json|--sav FILE 8086|riscv [LEVEL] [TOP] [LIMIT], or --suite MANIFEST CPU [LEVEL]"); }
        std::string const mode = argv[1], kind = argv[3];
        if(mode == "--suite" || mode == "--suite-saves")
        {
            std::filesystem::path const manifest_path = argv[2];
            std::ifstream stream(manifest_path);
            if(!stream) { throw std::runtime_error("cannot open mapped CPU manifest"); }
            nlohmann::json manifest; stream >> manifest;
            auto const source = manifest_path.parent_path() / manifest.at("source").get<std::string>();
            bool const saved_suite = mode == "--suite-saves";
            if(saved_suite && argc < 5) { throw std::runtime_error("--suite-saves requires the save directory after CPU kind"); }
            auto const level = static_cast<std::uint8_t>(saved_suite ? (argc > 5 ? std::stoul(argv[5]) : 4) : (argc > 4 ? std::stoul(argv[4]) : 4));
            auto const fixtures = manifest.contains("cases") ? manifest.at("cases") : nlohmann::json::array({manifest});
            for(auto const& fixture: fixtures)
            {
                auto const top = fixture.at("top").get<std::string>();
                std::cout << top << ": ";
                auto const* uart = fixture.contains("uart_bytes") ? &fixture.at("uart_bytes") : nullptr;
                auto const* debug = fixture.contains("debug_registers") ? &fixture.at("debug_registers") : nullptr;
                if(saved_suite)
                {
                    auto const save = std::filesystem::path(argv[4]) / (top + "-O" + std::to_string(level) + ".sav");
                    sav_cpu_circuit circuit(save);
                    run(circuit, kind, fixture.value("clock_budget", 30000u), &fixture.at("expected"), uart, debug);
                }
                else
                {
                    auto synthesized = synthesize_with_embedded_yosys(source, top, level);
                    mapped_cpu_circuit circuit(synthesized.netlist_json, top);
                    if(!circuit.imported.warnings.empty()) { throw std::runtime_error("mapped CPU warning: " + circuit.imported.warnings.front()); }
                    run(circuit, kind, fixture.value("clock_budget", 30000u), &fixture.at("expected"), uart, debug);
                }
            }
            return 0;
        }
        std::string const top = argc > 5 ? argv[5] : kind == "8086" ? "x8086_top" : "rv32i_top";
        unsigned const limit = argc > 6 ? std::stoul(argv[6]) : 65536;
        if(mode == "--sav") { sav_cpu_circuit circuit(argv[2]); run(circuit, kind, limit); }
        else
        {
            std::string json;
            if(mode == "--source")
            {
                auto const level = static_cast<std::uint8_t>(argc > 4 ? std::stoul(argv[4]) : 3);
                auto synthesized = synthesize_with_embedded_yosys(argv[2], top, level);
                json = std::move(synthesized.netlist_json);
                std::cout << "Yosys cells=" << synthesized.cells << '\n';
            }
            else if(mode == "--json")
            {
                std::ifstream stream(argv[2]);
                if(!stream) { throw std::runtime_error("cannot read JSON netlist"); }
                std::ostringstream buffer; buffer << stream.rdbuf(); json = buffer.str();
            }
            else { throw std::runtime_error("unknown runner mode"); }
            mapped_cpu_circuit circuit(json, top);
            if(!circuit.imported.warnings.empty()) { throw std::runtime_error("mapped CPU import warning: " + circuit.imported.warnings.front()); }
            std::cout << "Mapped PE models=" << circuit.imported.models << '\n';
            run(circuit, kind, limit);
        }
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
