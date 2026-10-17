#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
using json = nlohmann::json;

struct saved_io
{
    using experiment = phy_engine::phy_lab_wrapper::experiment;
    experiment ex;
    phy_engine::phy_lab_wrapper::pe::circuit circuit;
    struct port { std::string id; unsigned low{}, width{1}; };
    std::map<std::string, std::vector<port>> inputs, outputs;

    explicit saved_io(std::filesystem::path const& file)
        : ex(experiment::load(file)), circuit(phy_engine::phy_lab_wrapper::pe::circuit::build_from(ex))
    {
        for(auto const& element : ex.elements())
        {
            auto const& data = element.data();
            if(!data.contains("Label") || !data["Label"].is_string()) { continue; }
            auto const label = data["Label"].get<std::string>();
            auto const model = data.value("ModelID", "");
            bool const input = model == "Logic Input" || model == "8bit Input";
            if(!input && model != "Logic Output" && model != "Eight Bit Display" && model != "8bit Display") { continue; }
            auto const open = label.find('[');
            port part{element.identifier()};
            if(open != std::string::npos)
            {
                auto const colon = label.find(':', open);
                if(colon == std::string::npos) { part.low = std::stoul(label.substr(open+1)); }
                else
                {
                    auto const high = std::stoul(label.substr(open+1, colon-open-1));
                    part.low = std::stoul(label.substr(colon+1));
                    if(high < part.low) { throw std::runtime_error("unsupported ascending physical IO label"); }
                    part.width = static_cast<unsigned>(high-part.low+1);
                }
            }
            if(part.low+part.width > 64) { throw std::runtime_error("physical IO exceeds trace width"); }
            (input ? inputs : outputs)[label.substr(0, open)].push_back(std::move(part));
        }
        for(auto const& [name, _] : inputs) { set(name, 0); }
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
        settle();
    }

    void set(std::string const& name, std::uint64_t value)
    {
        for(auto const& part : inputs.at(name))
        {
            auto const mask = part.width == 64 ? ~std::uint64_t{} : (std::uint64_t{1} << part.width)-1;
            ex.get_element(part.id).data()["Properties"][part.width == 1 ? "开关" : "十进制"] = (value >> part.low) & mask;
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
        for(auto const& part : outputs.at(name))
        {
            auto const& data = ex.get_element(part.id).data();
            auto const byte = part.width == 1 ? static_cast<std::uint64_t>(data["Properties"].value("状态", 0.0) != 0.0)
                                             : static_cast<std::uint64_t>(data["Statistics"].value("十进制", 0.0));
            value |= byte << part.low;
        }
        return value;
    }

    static std::map<std::string, unsigned> widths(std::map<std::string, std::vector<port>> const& ports)
    {
        std::map<std::string, unsigned> result;
        for(auto const& [name, parts] : ports)
        {
            for(auto const& part : parts) { result[name] = std::max(result[name], part.low+part.width); }
        }
        return result;
    }
};

struct comparator
{
    saved_io baseline, candidate;
    std::ofstream trace;
    std::uint64_t phases{}, digest{14695981039346656037ull};

    comparator(char const* reference, char const* proposed, char const* output)
        : baseline(reference), candidate(proposed)
    {
        if(saved_io::widths(baseline.inputs) != saved_io::widths(candidate.inputs) ||
           saved_io::widths(baseline.outputs) != saved_io::widths(candidate.outputs))
        { throw std::runtime_error("candidate changed public physical IO ports"); }
        if(output != nullptr)
        {
            trace.open(output);
            if(!trace) { throw std::runtime_error("cannot open per-clock trace output"); }
        }
    }

    void set(std::string const& name, std::uint64_t value)
    {
        baseline.set(name, value); candidate.set(name, value);
    }

    void phase(char const* label, unsigned cycle)
    {
        baseline.settle(); candidate.settle();
        json values = json::object();
        for(auto const& [name, _] : baseline.outputs)
        {
            auto const expected = baseline.read(name), actual = candidate.read(name);
            if(expected != actual)
            {
                throw std::runtime_error("clock " + std::to_string(cycle) + " " + label + ": " + name +
                    "=" + std::to_string(actual) + ", baseline=" + std::to_string(expected));
            }
            values[name] = expected;
        }
        auto const encoded = values.dump();
        for(unsigned char byte : encoded) { digest = (digest ^ byte) * 1099511628211ull; }
        ++phases;
        if(trace.is_open()) { trace << json{{"cycle", cycle}, {"phase", label}, {"outputs", std::move(values)}}.dump() << '\n'; }
    }

    unsigned run(unsigned limit)
    {
        set("clk", 0); set("rst_n", 0);
        baseline.settle(); candidate.settle();
        // Synchronous reset does not specify outputs before its first edge.
        set("clk", 1); phase("reset-rise", 0);
        set("clk", 0); phase("reset-fall", 0);
        set("rst_n", 1); phase("reset-release", 0);
        unsigned cycle{};
        for(cycle = 1; cycle <= limit; ++cycle)
        {
            set("clk", 1); phase("rise", cycle);
            bool const stopped = baseline.read("halted") || baseline.read("faulted");
            set("clk", 0); phase("fall", cycle);
            if(stopped) { break; }
            if(cycle % 2048 == 0) { std::cout << "Trace compared " << cycle << " clocks\n" << std::flush; }
        }
        if(cycle > limit) { throw std::runtime_error("CPU trace exceeded the clock budget"); }
        for(unsigned idle{}; idle < 8; ++idle)
        {
            set("clk", 1); phase("halt-hold-rise", cycle);
            set("clk", 0); phase("halt-hold-fall", cycle);
        }
        if(baseline.inputs.contains("debug_reg") && baseline.inputs.contains("debug_byte"))
        {
            for(unsigned reg : std::array<unsigned, 6>{1, 2, 3, 4, 5, 10})
            {
                set("debug_reg", reg);
                for(unsigned byte{}; byte < 4; ++byte)
                {
                    set("debug_byte", byte); phase("scan-select", cycle);
                    bool valid{};
                    for(unsigned wait{}; wait < 128; ++wait)
                    {
                        set("clk", 1); phase("scan-rise", cycle);
                        valid = baseline.read("debug_valid") != 0;
                        set("clk", 0); phase("scan-fall", cycle);
                        if(valid) { break; }
                    }
                    if(!valid) { throw std::runtime_error("debug scan trace exceeded its clock budget"); }
                }
            }
        }
        return cycle;
    }
};
}

int main(int argc, char** argv)
{
    try
    {
        if(argc != 4 && argc != 5)
        { throw std::runtime_error("usage: saved_cpu_trace BASELINE.sav CANDIDATE.sav CLOCK_LIMIT [TRACE.jsonl]"); }
        comparator comparison(argv[1], argv[2], argc == 5 ? argv[4] : nullptr);
        auto const halt = comparison.run(std::stoul(argv[3]));
        std::cout << "Saved CPU per-clock trace PASS\n"
                  << json{{"halt_cycle", halt}, {"compared_phases", comparison.phases},
                          {"public_outputs", comparison.baseline.outputs.size()}, {"trace_digest", comparison.digest}}.dump()
                  << '\n';
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
