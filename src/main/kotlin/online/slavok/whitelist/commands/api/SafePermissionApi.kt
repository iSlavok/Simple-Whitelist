//? if <1.22 {
package online.slavok.whitelist.commands.api

import me.lucko.fabric.api.permissions.v0.Permissions
import net.minecraft.server.command.ServerCommandSource
import java.util.function.Predicate

// Excluded on 26+: fabric-permissions-api is not available there and the >=1.22
// branch of Permission gates on the vanilla command permission instead.
object SafePermissionApi {
    fun check(
        source: ServerCommandSource,
        permission: String,
        vanillaFallback: Predicate<ServerCommandSource>,
    ): Boolean {
        // Query the permission provider (LuckPerms, etc.); fall back to the vanilla
        // check ourselves. Permissions.check(source, permission, int) does that fallback
        // internally, but it hard-references the operator-level API, whose intermediary
        // id keeps moving and which 1.21.11 removed outright — NoSuchMethodError on
        // player join. The fallback comes from Permission, which compiles the right one
        // for this version.
        return Permissions.getPermissionValue(source, permission)
            .orElseGet { vanillaFallback.test(source) }
    }
}
//?}
