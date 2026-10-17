#include <phy_engine/phy_lab_wrapper/pe_sim.h>

#include <algorithm>
#include <cctype>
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
using logic = phy_engine::model::digital_node_statement_t;

struct saved_chat
{
    phy_engine::phy_lab_wrapper::experiment experiment;
    phy_engine::phy_lab_wrapper::pe::circuit circuit;
    struct part { std::string id; unsigned low{}, width{1}; };
    std::map<std::string, std::vector<part>> inputs, outputs;
    unsigned display_cells{};

    explicit saved_chat(std::filesystem::path const& path)
        : experiment(phy_engine::phy_lab_wrapper::experiment::load(path))
    {
        for(auto const& element : experiment.elements())
        {
            auto const& data = element.data();
            if(!data.contains("Label") || !data["Label"].is_string()) { continue; }
            auto const model = data.value("ModelID", "");
            bool const input = model == "Logic Input" || model == "8bit Input";
            if(!input && model != "Logic Output" && model != "Eight Bit Display" && model != "8bit Display") { continue; }
            auto const label = data["Label"].get<std::string>();
            auto const open = label.find('[');
            part port{element.identifier()};
            if(open != std::string::npos)
            {
                auto const colon = label.find(':', open);
                if(colon == std::string::npos) { port.low = std::stoul(label.substr(open+1)); }
                else
                {
                    auto const high = std::stoul(label.substr(open+1, colon-open-1));
                    port.low = std::stoul(label.substr(colon+1));
                    if(high < port.low) { throw std::runtime_error("ascending physical IO is unsupported"); }
                    port.width = high-port.low+1;
                }
            }
            (input ? inputs : outputs)[label.substr(0, open)].push_back(std::move(port));
        }
        if(!inputs.contains("clk") || !inputs.contains("rst_n") || !inputs.contains("char_in") || !inputs.contains("char_commit"))
        { throw std::runtime_error("full core acceptance requires the manual/test clock SAV"); }
        if(inputs["char_in"].size() != 1 || inputs["char_in"].front().width != 8)
        { throw std::runtime_error("SAV must contain one physical eight-bit character input"); }
        if(!outputs.contains("display_bytes") || outputs["display_bytes"].empty())
        { throw std::runtime_error("SAV does not contain separately wired physical byte displays"); }
        display_cells = static_cast<unsigned>(outputs["display_bytes"].size());
        if(display_cells > 80) { throw std::runtime_error("physical byte screen exceeds supported 80 cells"); }
        for(auto const& [name, _] : inputs) { set(name, 0); }
        circuit = phy_engine::phy_lab_wrapper::pe::circuit::build_from(experiment);
        circuit.set_analyze_type(PHY_ENGINE_ANALYZE_TR);
        circuit.set_tr(1e-9, 1e-9);
        circuit.analyze();
    }

    void set(std::string const& name, std::uint64_t value)
    {
        for(auto const& port : inputs.at(name))
        {
            if(port.low + port.width > 64) { throw std::runtime_error("input is wider than replay value"); }
            auto const mask = port.width == 64 ? ~std::uint64_t{} : (std::uint64_t{1} << port.width)-1;
            experiment.get_element(port.id).data()["Properties"][port.width == 1 ? "开关" : "十进制"] = (value >> port.low) & mask;
        }
    }

    void settle()
    {
        circuit.sync_inputs_from_pl(experiment);
        circuit.digital_clk();
    }

    std::uint64_t read(std::string const& name) const
    {
        std::uint64_t value{};
        for(auto const& port : outputs.at(name))
        {
            if(port.low + port.width > 64) { throw std::runtime_error("use display_hex for the wide byte display"); }
            for(unsigned pin{}; pin < port.width; ++pin)
            {
                auto const bit = port.low+port.width-1-pin;
                auto const state = circuit.logic_state(port.id, pin);
                if(state != logic::false_state && state != logic::true_state)
                { throw std::runtime_error("undefined physical output " + name + " at bit " + std::to_string(bit)); }
                if(state == logic::true_state) { value |= std::uint64_t{1} << bit; }
            }
        }
        return value;
    }

    std::string display() const
    {
        std::vector<unsigned> bytes(display_cells);
        for(auto const& port : outputs.at("display_bytes"))
        {
            if(port.width != 8 || port.low >= display_cells*8 || port.low % 8)
            { throw std::runtime_error("physical display byte is unaligned or outside the visible screen"); }
            for(unsigned pin{}; pin < 8; ++pin)
            {
                auto const state = circuit.logic_state(port.id, pin);
                if(state != logic::false_state && state != logic::true_state)
                { throw std::runtime_error("undefined physical display bit " + std::to_string(port.low+7-pin)); }
                if(state == logic::true_state) { bytes[port.low/8] |= 1u << (7-pin); }
            }
        }
        std::string result(display_cells*2, '0');
        constexpr char digits[] = "0123456789abcdef";
        for(unsigned cell{}; cell < display_cells; ++cell)
        {
            result[(display_cells-cell-1)*2] = digits[bytes[cell] >> 4];
            result[(display_cells-cell-1)*2+1] = digits[bytes[cell] & 15];
        }
        return result;
    }
};
}

int main(int argc, char** argv)
{
    try
    {
        if(argc != 4)
        { throw std::runtime_error("usage: saved_chat_sim CHAT.sav INDEPENDENT_RTL_ORACLE.jsonl REPORT.json"); }
        saved_chat chat(argv[1]);
        std::ifstream oracle(argv[2]);
        if(!oracle) { throw std::runtime_error("cannot open independent chat RTL oracle"); }
        std::string line, emitted;
        std::uint64_t phases{}, output_checks{}, display_checks{}, display_snapshots{}, digest{14695981039346656037ull};
        json snapshots = json::array();
        bool previous_clock{};
        std::map<std::string, std::uint64_t> input_state;
        while(std::getline(oracle, line))
        {
            if(line.empty()) { continue; }
            auto const record = json::parse(line);
            if(record.contains("metadata")) { continue; }
            for(auto const& [name, value] : record.at("inputs").items())
            { input_state[name] = value.get<std::uint64_t>(); chat.set(name, input_state[name]); }
            chat.settle();
            for(auto const& [name, value] : record.at("outputs").items())
            {
                auto const expected = value.get<std::uint64_t>(), actual = chat.read(name);
                if(expected != actual)
                { throw std::runtime_error("phase " + std::to_string(phases) + ": " + name + "=" + std::to_string(actual) +
                                           ", independent RTL=" + std::to_string(expected)); }
                for(auto const& part : chat.outputs.at(name)) { output_checks += part.width; }
                digest = (digest ^ actual) * 1099511628211ull;
            }
            bool const clock = input_state["clk"] != 0;
            if(clock && !previous_clock && record.at("outputs").value("tx_valid", 0u) &&
               record.at("outputs").value("tx_reply", 1u))
            { emitted.push_back(static_cast<char>(chat.read("tx_char"))); }
            previous_clock = clock;
            if(record.contains("display_hex"))
            {
                auto expected = record.at("display_hex").get<std::string>();
                std::transform(expected.begin(), expected.end(), expected.begin(), [](unsigned char c) { return std::tolower(c); });
                if(expected.size() != chat.display_cells*2) { throw std::runtime_error("oracle display hex does not match physical byte count"); }
                auto const actual = chat.display();
                if(expected != actual)
                { throw std::runtime_error("phase " + std::to_string(phases) + ": physical byte display differs from independent RTL"); }
                display_checks += chat.display_cells*8;
                ++display_snapshots;
                snapshots.push_back(json{{"phase", phases}, {"stage", record.value("stage", "")}, {"display_hex", actual}});
            }
            ++phases;
            if(phases % 16384 == 0) { std::cout << "Compared " << phases << " physical chat phases\n" << std::flush; }
        }
        if(!oracle.eof() || phases < 10 || !display_snapshots)
        { throw std::runtime_error("chat oracle is incomplete"); }
        json result{{"passed", true}, {"compared_phases", phases}, {"defined_control_bit_checks", output_checks},
                    {"physical_display_bit_checks", display_checks}, {"display_snapshots", display_snapshots},
                    {"complete_sav_elements", chat.experiment.elements().size()},
                    {"neural_output_stream", emitted}, {"control_trace_digest", digest}, {"snapshots", std::move(snapshots)}};
        std::ofstream report(argv[3]);
        if(!report) { throw std::runtime_error("cannot write chat acceptance report"); }
        report << result.dump(2) << '\n';
        std::cout << "Self-contained saved chat RTL comparison PASS: " << phases << " phases, " << display_checks << " display bit checks\n";
        return 0;
    }
    catch(std::exception const& error) { std::cerr << error.what() << '\n'; return 1; }
}
