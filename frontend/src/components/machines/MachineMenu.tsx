import { useIsMobile } from "../../useIsMobile";
import { QuarantineMenuItem } from "../QuarantineMenuItem";
import { Menu } from "../ui";

/** The ⋯ menu of a machine (a card or a revoked row): what is left over after the main actions. */
export function MachineMenu({ machineId, name }: { machineId: string; name: string }) {
  const phone = useIsMobile();
  return (
    <Menu label={`More actions for ${name}`} size={phone ? "lg" : "md"}>
      <QuarantineMenuItem sourceKind="machine" sourceId={machineId} name={name} />
    </Menu>
  );
}
