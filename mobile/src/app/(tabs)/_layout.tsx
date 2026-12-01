import { Ionicons } from '@expo/vector-icons';
import { Redirect, Tabs } from 'expo-router';
import { ActivityIndicator, View, type ColorValue } from 'react-native';

import { useTheme } from '@/hooks/use-theme';
import { useAuth } from '@/lib/auth';

type IconName = React.ComponentProps<typeof Ionicons>['name'];

function icon(focusedName: IconName, name: IconName) {
  return ({ focused, color }: { focused: boolean; color: ColorValue }) => (
    <Ionicons name={focused ? focusedName : name} size={22} color={color as string} />
  );
}

export default function TabsLayout() {
  const { token, loading } = useAuth();
  const colors = useTheme();

  if (loading) {
    return (
      <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.background }}>
        <ActivityIndicator color={colors.tint} />
      </View>
    );
  }

  if (!token) return <Redirect href="/login" />;

  return (
    <Tabs
      screenOptions={{
        headerShown: false,
        tabBarActiveTintColor: colors.tint,
        tabBarInactiveTintColor: colors.textSecondary,
        tabBarStyle: { backgroundColor: colors.backgroundElement, borderTopColor: colors.border },
      }}
    >
      <Tabs.Screen
        name="index"
        options={{ title: '待办', tabBarIcon: icon('checkbox', 'checkbox-outline') }}
      />
      <Tabs.Screen
        name="runs"
        options={{ title: '运行', tabBarIcon: icon('pulse', 'pulse-outline') }}
      />
      <Tabs.Screen
        name="new"
        options={{ title: '派任务', tabBarIcon: icon('create', 'create-outline') }}
      />
      <Tabs.Screen
        name="me"
        options={{ title: '我的', tabBarIcon: icon('person', 'person-outline') }}
      />
    </Tabs>
  );
}
